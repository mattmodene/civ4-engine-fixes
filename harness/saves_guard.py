"""The guard around the profile's ``Saves`` folder for every launch the harness makes.

A launched game can delete and overwrite the player's saves: a new game started with ``quickstart`` removed the autosaves and rewrote the
initial autosave and ``WorldBuilder/WBQuickSave``, with ``autosaveinterval`` held at 0 ``[observed]``. Which part of the game or mod does it
is not established, so the whole folder is protected and not a list of files.

* **Before the launch** (``SavesGuard.__enter__``): the watch on the game processes starts first, and a game seen while the files are copied
  refuses the launch (it may have been writing what was copied). Every file under ``Saves`` is copied into ``<run folder>/saves-guard/<stamp>/files/`` and
  each copy is checked against the source's sha256; ``manifest.json`` records the hashes, and a marker beside ``Saves`` names the run folder
  while the guard is open. Any failure refuses the launch (``SavesError``): a link or a special file inside ``Saves``, an unreadable entry, a
  full disk, a marker left by a run that did not finish. ``launch_hold.start_game`` launches nothing without a held guard (``require_held``).
* **After the game has ended** (``SavesGuard.__exit__``): every file that is missing or changed is put back and verified by hash, and named. A
  changed file's content is kept first, in ``replaced/``. New files are named and left alone: a run's own saves (make-save) stay, and nothing
  in ``Saves`` is ever deleted but a half-written copy a killed put-back of this guard left (a ``<save>.civml-part`` that, looked at just
  before it is removed, is a plain file holding only the first bytes of the backed-up ``<save>``, so nothing is lost with it). Any other
  file or link of that name is kept as it is, and putting ``<save>`` back then fails and says so. While a game runs (the run's, an attached or developer-launched one, any) nothing is written; the check is
  made again before each file, with a check that the file still holds what was judged.
* **A game that is not this run's.** The guard watches the game processes for as long as it is held. A game is this run's only when it is
  the recorded game of one of the run's launches (pid and start time) and is **proven** to be that launch's (``judge_game``): its command line
  carries the asked mod word and no other mod (none when none was asked), no save but the asked one, it started within
  ``waits.LAUNCH_ORIGIN`` of the manager's reply, and nothing else was seen up before it was recorded. Any other may be the player's own,
  and its saves are theirs: then only missing files are put back, every changed file is left and named, the backup stays open and the command
  fails; the run does not touch that game at all (``own_game``). A game that restarts itself (Load a Mod) has no record, so it counts as not this run's: nothing shows that it is. A look that fails,
  a watcher that has died or does not stop, and an unreadable process table count the same way: what ran then is not known.
* **The case this gets wrong.** A launch that silently failed, then the player's own game within the window with the command line that launch
  asked for: the same mod word (their own start of that mod through the manager too, which sends the same word), or, for a launch with no mod
  (``--no-mod``), ANY unmodded game, because there is no word to compare. It is taken for the run's: it is driven and ended like the run's own
  game, and its changed saves are replaced, each one kept in ``replaced/`` and named with that path.
* **The save word.** On Steam the game's command line holds ``/FXSLOAD="Z:\\...\\<name>.CivBeyondSwordSave``, with an opening quote and no closing
  one, and ``judge_game`` matches it ``[observed]`` (2026-12-22). **Not yet observed**: its form on Heroic, and how long Heroic takes to start
  the game. The command line is recorded in ``run-game.json`` for that.
* **What this cannot see.** A game that starts and ends between two looks (``WATCH_SECONDS``). A file changed by hand, or by another
  program, while the guard is held and no game was seen: it is put back like any other change. In every case the content that was replaced is
  kept in ``replaced/``, and the line that names the file says so.
* **Launches and the close.** A game can come up late, or be started again by another process of the run (a relaunch). The run records
  every launch and how it ended (``run_record``); the holder keeps holding while ``outstanding`` names one (``launch_hold.hold_until_gone``),
  judged by events (the launcher's and the game's process ending), a time limit only for what never reports. Closing and launching take the
  record's lock, so a launch either finds the guard open and is seen by it, or is refused. When a launch may have started a game that was
  never recorded, the files are put back but the backup stays open: the next launch is refused until ``recover``.
* **Recovery** (``recover``; ``civ4-test launch-hold --run-dir D --restore-saves``): for a run that did not finish. It puts missing files back
  with ``--yes``. A file that differs from the backup was written after it, perhaps by the player's own later game, so it is replaced only
  with ``--overwrite-changed`` as well; ``--keep-current`` closes the record and leaves such files as they are.

Standard library only. Nothing here starts, stops or signals a process.
"""

from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import json
import os
import pathlib
import re
import shutil
import stat
import threading
import time
from collections.abc import Callable, Iterator

import common
import run_lock
import run_record as rr
import waits
from recovery import saves_cmd as recovery_cmd
from saves import sha256_file

SCHEMA = "civ4-test-saves-guard"
VERSION = 1
GUARD_DIR = "saves-guard"                      # in the run folder
MARKER_NAME = "civ4-test-saves-guard.json"     # beside Saves, in the profile folder, while a guard is open
MANIFEST = "manifest.json"
FILES = "files"
REPLACED = "replaced"
HELD = "held"                                  # flock'ed by the live guard; the kernel drops the lock however the process ends
CLOSING = "closing"                            # the guard is on its way out: no launch may start against it
PART = ".civml-part"
REMOVED_HALF = "saves: removed a half-written copy an interrupted put-back left (the whole file is in the backup)"
LOG = "messages.log"                           # in the backup folder: the lines the caller's log could not take
WATCH_SECONDS = 1.0                            # how often the guard looks for game processes while it is held
JOIN_SECONDS = 10.0                            # failure bound for the watcher to stop: reaching it counts as a game not seen, never as none
EXIT_OK, EXIT_USAGE, EXIT_ASK = 0, 2, 3
EXIT_HELD = 4   # a live harness command holds the backup


class SavesError(common.HarnessError):
    """The Saves folder could not be protected or put back; the message says why and what to do."""

    def __init__(self, message: str, code: int = 4):
        super().__init__(message, code)


def marker_path(saves: pathlib.Path) -> pathlib.Path:
    return saves.parent / MARKER_NAME


def read_json(path: pathlib.Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def scan(saves: pathlib.Path, odd: list[str] | None = None) -> tuple[list[str], list[str]]:
    """(files, folders) under ``saves`` as sorted relative paths. ``saves`` itself may be a link; anything inside that is neither a plain file
    nor a folder raises: it could not be copied and put back faithfully, and a game could delete through it. With ``odd`` (after the game),
    such an entry, or a folder that cannot be listed, is added there and the rest is still listed."""
    files: list[str] = []
    dirs: list[str] = []

    def walk(folder: pathlib.Path, prefix: str) -> None:
        try:
            with os.scandir(folder) as entries:
                found = list(entries)
        except OSError:
            if odd is None:
                raise
            odd.append(prefix.rstrip("/") or ".")
            return
        for entry in found:
            rel = prefix + entry.name
            mode = entry.stat(follow_symlinks=False).st_mode
            if stat.S_ISDIR(mode):
                dirs.append(rel)
                walk(pathlib.Path(entry.path), rel + "/")
            elif stat.S_ISREG(mode):
                files.append(rel)
            elif odd is None:
                raise SavesError(f"{entry.path} is a link or a special file, which this guard cannot protect")
            else:
                odd.append(rel)

    if os.path.lexists(saves):
        walk(saves, "")
    return sorted(files), sorted(dirs)


def _copy_verified(src: pathlib.Path, dest: pathlib.Path, sha: str, before_replace: Callable[[], None] | None = None) -> None:
    """``src`` to ``dest`` (mtime kept) through a temporary name beside it, moved into place only once its sha256 is ``sha``. The temporary
    file is made new (a file or link already there is refused, never written through or removed) and is removed again only as
    ``_remove_half`` allows."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + PART)
    try:
        os.close(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        raise SavesError(f"its temporary name is taken: {part}; move that file away and retry", common.EXIT_IO) from None
    mine = True
    try:
        shutil.copy2(src, part)
        with open(part, "rb") as fh:
            os.fsync(fh.fileno())
        if sha256_file(part) != sha:
            raise SavesError(f"the copy of {src} does not match its sha256", common.EXIT_IO)
        if before_replace is not None:
            before_replace()
        os.replace(part, dest)
        mine = False
    finally:
        if mine:
            with contextlib.suppress(OSError):   # what stays is listed as a new file
                _remove_half(src, part)


def _generations(run_dir: pathlib.Path) -> list[pathlib.Path]:
    root = run_dir / GUARD_DIR
    return sorted((p for p in root.iterdir() if (p / MANIFEST).is_file()), key=lambda p: (p / MANIFEST).stat().st_mtime_ns) if root.is_dir() else []


def _damaged(gen: pathlib.Path, what: str) -> SavesError:
    """The refusal for a backup folder that cannot be read, with the way out: nothing of the tool can tell what it held."""
    return SavesError(f"{gen} is a damaged saves backup ({what}); nothing was written. First make sure no launch of this run is still running. Then the way out, by hand: compare the Saves folder with the "
                      f"copies in {gen / FILES} and put back what is lost; move {gen} out of {gen.parent}; run the recovery steps again; then "
                      f"remove the marker {MARKER_NAME} beside the Saves folder, if it is there (without one, nothing was launched under this "
                      "backup)", common.EXIT_IO)


def _open_generation(run_dir: pathlib.Path) -> tuple[pathlib.Path, dict] | None:
    """The newest backup of ``run_dir`` that is not closed, with its manifest. A backup folder whose manifest is missing or is not one is
    damaged: it is never taken for nothing to restore."""
    root = run_dir / GUARD_DIR
    for gen in sorted(root.iterdir()) if root.is_dir() else ():
        if gen.is_dir() and not (gen / MANIFEST).is_file():
            if (gen / HELD).is_file():   # taken before the first copy: held means a launch is at work in this folder now
                with _lock(gen) as free:
                    if not free:
                        raise SavesError(f"a launch is still copying the Saves folder into {gen}: wait until it has finished (or end it), "
                                         "then run this again. Nothing was done", EXIT_HELD)
            raise _damaged(gen, f"it holds no {MANIFEST}")
    for gen in reversed(_generations(run_dir)):
        man = read_json(gen / MANIFEST)
        if man is None or man.get("schema") != SCHEMA or man.get("version") != VERSION:
            raise _damaged(gen, f"{MANIFEST} is not a saves-guard manifest")
        if not man.get("closed"):
            return gen, man
    return None


@dataclasses.dataclass(frozen=True)
class OpenBackup:
    folder: pathlib.Path
    held: bool   # a live harness command holds it and closes it itself


def open_backup(run_dir: pathlib.Path) -> OpenBackup | None:
    """``run_dir``'s backup that is not closed (the ``Saves`` folder still needs ``recover``, or its holder's end), or None. Raises SavesError
    for a manifest that is not ours."""
    found = _open_generation(pathlib.Path(run_dir))
    if found is None:
        return None
    with _lock(found[0]) as free:
        return OpenBackup(found[0], not free)


@contextlib.contextmanager
def _lock(gen: pathlib.Path) -> Iterator[bool]:
    """Try to take the generation's lock; yields False when a live process already holds it."""
    with open(gen / HELD, "a+b") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def process_facts(pid: int) -> tuple[float | None, list[str] | None]:
    """(start time in epoch seconds, argument vector) of ``pid``; None for what cannot be read."""
    try:
        words = (run_lock.PROC / str(pid) / "cmdline").read_bytes().split(b"\0")
    except OSError:
        return run_lock.pid_start_epoch(pid), None
    argv = [w.decode("utf-8", "replace") for w in words if w]
    return run_lock.pid_start_epoch(pid), argv or None


def _mod_name(word: str) -> str:
    """The mod a ``mod=`` word names: ``mod= mods\\X``, ``mod=\\X`` and ``mod=Mods/X/`` all name X."""
    value = word.split("=", 1)[1].strip().replace("/", "\\").strip("\\").casefold()
    return value.removeprefix("mods\\").strip("\\")


def _words_problem(argv: list[str], mod: str | None, save: str | None) -> tuple[str, str]:
    """(why this command line is not the asked launch's, or ""; what was seen of the save word)."""
    mods_said = [w.strip() for w in argv if w.lstrip().casefold().startswith("mod=")]
    loads = [i for i, w in enumerate(argv) if w.lstrip().casefold().startswith("/fxsload")]
    if mod is None and mods_said:
        return "it has a mod= word and no mod was asked for", "not checked"
    if mod is not None:
        asked = f"mod= mods\\{mod}".casefold()
        if asked not in [w.replace("/", "\\").rstrip("\\").casefold() for w in mods_said]:
            return f"the asked word `mod= mods\\{mod}` is not on its command line", "not checked"
        if any(_mod_name(w) != mod.casefold() for w in mods_said):
            return "another mod= word on its command line names a different mod", "not checked"
    if save is None:
        return ("it has a /fxsload word and no save was asked for", "not asked for") if loads else ("", "none asked")
    if not loads:
        return "", "not seen"
    named = re.compile(re.escape("\\" + save.casefold()) + r"(?=[\"\s]|$)")
    for n, i in enumerate(loads):   # a path with spaces may arrive split into several words
        word = " ".join(argv[i:loads[n + 1] if n + 1 < len(loads) else None])
        if not named.search(word.replace("/", "\\").casefold()):
            return "its /fxsload word names another file", "names another file"
    return "", "matched"


def judge_game(run_dir: pathlib.Path, launch_id: str, mod: str | None, save: str | None, replied: float) -> str:
    """Whether the game recorded for ``launch_id`` is the one this launch asked for, written on the launch's entry with its argument vector
    (in the run folder only). Proven only when its command line carries the asked mod and no other, no save but the asked one, and it started
    within ``waits.LAUNCH_ORIGIN`` of the manager's reply; anything that cannot be read is unproven. Another game seen meanwhile is counted
    apart (``SavesGuard.foreign``). Returns why it is unproven, or ""."""
    entry = next((e for e in rr.launches(run_dir) if e.get("id") == launch_id and e.get("pid")), None)
    if entry is None:
        return ""
    epoch, argv = process_facts(entry["pid"])
    save_word = "not checked"
    if argv is None or epoch is None or run_lock.pid_start(entry["pid"]) not in (entry.get("pid_start"), None):
        why = "its command line or start time could not be read"
    else:
        why, save_word = _words_problem(argv, mod, save)
        if not why and epoch - replied > waits.LAUNCH_ORIGIN:
            why = f"it started {epoch - replied:.0f} s after the manager's reply (the window is {waits.LAUNCH_ORIGIN:.0f} s)"
    if not why and entry.get("others"):
        why = "another game was seen before it was recorded"
    rr.update_launch(run_dir, launch_id, ("seen", "ended"), origin="unproven" if why else "proven", origin_why=why, argv=argv,
                     save_word=save_word)
    return why


def begin_launch(run_dir: pathlib.Path, launcher_pid: int, launched_epoch: float) -> str:
    """Record a launch that is about to be made (``run_record.begin_launch``), only if a live guard holds the run's backup and is not
    closing: both under the record's lock, so the guard cannot close between the check and the record."""
    with rr.locked(run_dir):
        require_held(run_dir)
        return rr.begin_launch(run_dir, launcher_pid, launched_epoch)


def _since(run_dir: pathlib.Path, earlier: set[str]) -> list[dict]:
    """The launches recorded since a backup was taken: all but the ids it already saw (no clock takes part)."""
    return [e for e in rr.launches(run_dir) if e.get("id") not in earlier]


def outstanding(run_dir: pathlib.Path, earlier: set[str], now: float | None = None) -> str | None:
    """What a launch not in ``earlier`` is still waited for, or None when every one has reached an end state. Decided by events: the
    launching process or the game's process ending (pid and start time). A limit is applied only to what never reports, and reaching it
    records a failure: an announced relaunch nothing followed (the announcer's own limits), a launch with no game seen (the game wait,
    ``waits.GAME_WATCH``, from the manager's reply or else from the request)."""
    now = time.time() if now is None else now
    with rr.locked(run_dir):
        for e in _since(run_dir, earlier):
            state = e.get("state")
            if state not in ("announced", "asked", "seen"):
                continue
            if state == "seen":
                if run_lock.pid_start(e["pid"]) == e["pid_start"]:
                    return f"the game pid {e['pid']} has not ended"
                rr.update_launch(run_dir, e["id"], ("seen",), state="ended")
                continue
            dead = e.get("launcher_start") is not None and run_lock.pid_start(e["launcher_pid"]) != e["launcher_start"]
            limit = e["since"] + e["bound"] if state == "announced" else (e.get("wait_from") or e["since"]) + waits.GAME_WATCH
            if dead:   # an announcement nobody followed started nothing; a launch asked for may have
                rr.update_launch(run_dir, e["id"], (state,), state="refused" if state == "announced" else "failed",
                                 why="the launching process ended before a game was seen")
            elif now >= limit:
                rr.update_launch(run_dir, e["id"], (state,), state="failed", why=f"nothing was reported for a launch in {limit - e['since']:.0f} s")
            else:
                return ("a relaunch has been announced" if state == "announced" else "a launch has been asked and its game is not seen yet")
    return None


def had_game(run_dir: pathlib.Path, earlier: set[str]) -> bool:
    return any(e.get("state") in ("seen", "ended") for e in _since(run_dir, earlier))


def unseen_launches(run_dir: pathlib.Path, earlier: set[str]) -> list[str]:
    """Why each launch not in ``earlier`` may have started a game which was never recorded (empty: none)."""
    return [e.get("why") or "the launch was not finished" for e in _since(run_dir, earlier) if e.get("state") in ("asked", "failed")]


def require_held(run_dir: pathlib.Path) -> None:
    """Refuse (SavesError) unless a live guard holds a verified backup for this run: the check ``launch_hold.start_game`` makes before it
    asks the manager to launch."""
    found = _open_generation(pathlib.Path(run_dir))
    if found is not None:
        with _lock(found[0]) as free:
            marker = read_json(marker_path(pathlib.Path(found[1]["saves"])))
            if (not free and marker and marker.get("generation") == str(found[0].resolve())
                    and not os.path.lexists(found[0] / CLOSING)):
                return
    raise SavesError("no saves guard holds a verified backup of the Saves folder for this run; nothing was launched")


def leftover(saves: pathlib.Path) -> str | None:
    """Why a new guard may not start: a marker an earlier run left beside ``saves``, or None."""
    marker = marker_path(saves)
    if not os.path.lexists(marker):
        return None
    data = read_json(marker) or {}
    if _closed_and_free(data):
        return None   # killed between closing the backup and removing its marker: cleared before the next backup
    run_dir = data.get("run_dir")
    if run_dir and pathlib.Path(data.get("generation", "")).is_dir():
        return (f"a backup of the Saves folder is still open ({marker}): a run is holding it, did not finish, or never saw the game it "
                "launched. Recover first: "
                f"`{recovery_cmd(run_dir)}`")
    return (f"{marker} names a saves backup that is not there ({data.get('generation')}). Compare the Saves folder with your own records, "
            "then remove that file by hand")


def _closed_and_free(marker: dict) -> bool:
    """Whether the marker names a backup that is closed and that no live guard holds."""
    gen = pathlib.Path(marker.get("generation") or "")
    if not gen.is_absolute() or not (read_json(gen / MANIFEST) or {}).get("closed"):
        return False
    with _lock(gen) as free:
        return free


def clear_closed_marker(saves: pathlib.Path, run_dir: pathlib.Path | None = None) -> bool:
    """Remove a marker whose backup is closed (of ``run_dir`` only, when given). True when one was removed."""
    data = read_json(marker_path(saves))
    if not data or not _closed_and_free(data):
        return False
    if run_dir is not None and pathlib.Path(data["generation"]).parent != run_dir.resolve() / GUARD_DIR:
        return False
    marker_path(saves).unlink(missing_ok=True)
    return True


def _content(path: pathlib.Path) -> str | None:
    """What is at ``path``: None nothing, "" something that is not a readable plain file, else its sha256."""
    if not os.path.lexists(path):
        return None
    if path.is_symlink() or not path.is_file():
        return ""
    try:
        return sha256_file(path)
    except OSError:
        return ""


def differences(saves: pathlib.Path, manifest: dict) -> tuple[list[str], dict[str, str], list[str], list[str]]:
    """(missing, changed, new, odd) of ``saves`` against the backup's manifest, judged by sha256. ``changed`` maps each file to what it
    holds now (``_content``); ``odd`` are entries that are no plain file or folder, or that cannot be listed."""
    missing: list[str] = []
    changed: dict[str, str] = {}
    for rel, meta in sorted(manifest["files"].items()):
        now = _content(saves / rel)
        if now is None:
            missing.append(rel)
        elif now != meta["sha256"]:
            changed[rel] = now
    odd: list[str] = []
    files, _dirs = scan(saves, odd)
    return missing, changed, sorted(set(files) - set(manifest["files"])), sorted(odd)


def _starts(whole: pathlib.Path, part: pathlib.Path) -> bool:
    """Whether the plain file ``part`` holds nothing but the first bytes of ``whole`` (all of them included)."""
    try:
        if not stat.S_ISREG(part.lstat().st_mode):
            return False
        with open(part, "rb") as some, open(whole, "rb") as full:
            while chunk := some.read(1 << 20):
                if full.read(len(chunk)) != chunk:
                    return False
        return True
    except OSError:
        return False


def _remove_half(whole: pathlib.Path, part: pathlib.Path) -> bool:
    """The one way a temporary copy is removed: only while it is, looked at just before, a plain file holding nothing but the first bytes of
    ``whole``. False when it is anything else (or gone); OSError when it cannot be removed."""
    if not _starts(whole, part):
        return False
    part.unlink()
    return True


def _half_copies(saves: pathlib.Path, gen: pathlib.Path, manifest: dict, new: list[str]) -> list[str]:
    """The files of ``new`` that are what a put-back which was killed left behind (``_copy_verified``): named after a backed-up file with
    ``PART`` and holding nothing but the first bytes of its copy, so removing one loses nothing. Any other file of that name is a new file."""
    return [rel for rel in new
            if rel.endswith(PART) and (name := rel[:-len(PART)]) in manifest["files"] and _starts(gen / FILES / name, saves / rel)]


def _remove_half_copies(saves: pathlib.Path, gen: pathlib.Path, parts: list[str], running: Callable[[], bool],
                        log: Callable[[str], None]) -> None:
    """Remove the half-written copies ``parts``, unless a game is up (checked before each). Each is looked at again as it is removed; one the
    put-back has already taken is passed over, one that now holds something else is left and said so."""
    for rel in parts:
        if running():
            break
        part = saves / rel
        if not os.path.lexists(part):
            continue
        try:
            removed = _remove_half(gen / FILES / rel[:-len(PART)], part)
        except OSError as exc:
            log(f"saves: a half-written copy could not be removed: {rel} ({exc.strerror or exc})")
            continue
        log(f"{REMOVED_HALF}: {rel}" if removed else f"saves: left alone, it is no longer a half-written copy: {rel}")


class _GameUp(Exception):
    pass


def _put_back(saves: pathlib.Path, gen: pathlib.Path, manifest: dict, judged: dict[str, str | None], running: Callable[[], bool],
              log: Callable[[str], None]) -> tuple[list[str], list[str]]:
    """Put back from the backup the files of ``judged`` (each with what it held when judged, ``_content``), each verified, the current
    content of an existing file kept first, in a folder under ``replaced/`` that is this call's own. Returns (put back, not put back); one
    failure does not stop the others, a running or lingering game does: it is checked again before each file."""
    done: list[str] = []
    failed: list[str] = []
    kept: pathlib.Path | None = None   # made with the first file that is kept: never a folder an earlier put-back used
    root = saves.resolve()

    def game_check() -> None:
        if running():
            raise _GameUp

    try:
        game_check()
        for rel in manifest.get("dirs", []):
            with contextlib.suppress(OSError):   # a file below it fails on its own if this matters
                if (saves / rel).parent.resolve().is_relative_to(root):   # never through a folder that is now a link
                    (saves / rel).mkdir(parents=True, exist_ok=True)
    except _GameUp:
        log("saves: a Civ4 game is up; nothing was written")
        return done, list(judged)
    # In name order, so a save goes back before a backed-up file of its temporary name: put back first, that file would block the save on every retry.
    for rel, was in sorted(judged.items()):
        target, sha = saves / rel, manifest["files"][rel]["sha256"]

        def unchanged_and_no_game(target: pathlib.Path = target, was: str | None = was) -> None:
            game_check()
            if _content(target) != was:
                raise SavesError("it changed after it was judged; left as it is")

        try:
            game_check()
            if was == "":
                raise SavesError("something other than a readable plain file is in its place")
            if not target.parent.resolve().is_relative_to(root):
                raise SavesError("its folder is now a link that leads out of Saves")
            part = target.with_name(target.name + PART)
            if os.path.lexists(part):   # what a killed put-back left goes; any other file of that name stays, and this file fails
                game_check()
                if rel + PART not in manifest["files"] and _remove_half(gen / FILES / rel, part):
                    log(f"{REMOVED_HALF}: {rel + PART}")
                else:
                    raise SavesError(f"a file that is not this guard's half-written copy has its temporary name: {part}; "
                                     "move it away and retry")
            if was is not None:
                kept = common.new_stamped_folder(gen / REPLACED) if kept is None else kept
                _copy_verified(target, kept / rel, was)
            _copy_verified(gen / FILES / rel, target, sha, before_replace=unchanged_and_no_game)
            if sha256_file(target) != sha:
                raise SavesError("it does not read back with its hash")
        except _GameUp:
            left = [r for r in judged if r not in done and r not in failed]
            log(f"saves: a Civ4 game is up; stopped before {rel}, {len(left)} file(s) not put back")
            return done, failed + left
        except (OSError, common.HarnessError) as exc:
            failed.append(rel)
            log(f"saves: NOT put back: {rel} ({exc})")
            continue
        done.append(rel)
        log(f"saves: put back {rel} " + ("(was deleted; sha256 verified)" if was is None else
                                          f"(was changed; sha256 verified); what it held is kept in {kept / rel}"))
    return done, failed


def _close(saves: pathlib.Path, gen: pathlib.Path, manifest: dict, how: str) -> None:
    manifest["closed"] = {"how": how, "at": time.time()}
    common.atomic_write(gen / MANIFEST, (json.dumps(manifest, indent=1, sort_keys=True) + "\n").encode())
    data = read_json(marker_path(saves))
    if data and data.get("generation") == str(gen.resolve()):
        marker_path(saves).unlink(missing_ok=True)


class SavesGuard:
    """Back up ``saves`` on entry, hold the backup, put back what is missing or changed on exit (see the module text). Enter it outside
    (before) the ini guard, so a backup that cannot be made refuses the launch before anything is edited. ``failed`` is True after an exit
    that did not leave the folder as it was (a game still running, a file that could not be put back): the caller returns non-zero."""

    def __init__(self, saves: pathlib.Path, run_dir: pathlib.Path, log: Callable[[str], None] = print,
                 running: Callable[[], bool] | None = None):
        self.saves = pathlib.Path(saves)
        self.run_dir = pathlib.Path(run_dir)
        self._log = log
        self.running = running or common.game_running
        self._game_up = common.game_up if running is None else lambda: "a Civ4 game is running" if running() else None
        self._sighted: set[tuple[int, str | None]] = set()
        self._seen_lock = threading.Lock()
        self._stop = threading.Event()
        self._watcher: threading.Thread | None = None
        self._watched_to_the_end = False
        self._look_failed = False
        self.gen: pathlib.Path | None = None
        self.manifest: dict = {}
        self.failed = False      # from entry until the backup is closed: the folder has not been shown to be as it was
        self.left_open = False   # put back as far as allowed, and recover() closes it
        self._left = False       # leave(): the exit judges and writes nothing
        self.put_back: list[str] = []
        self._held = None

    @property
    def restored(self) -> bool:
        return self.gen is not None and not self.failed

    def log(self, text: str) -> None:
        """The caller's log; a line it cannot take (standard output gone) goes to the backup folder and nothing is raised."""
        try:
            self._log(text)
        except Exception:  # noqa: BLE001 - logging never stops a put-back
            if self.gen is not None:
                with contextlib.suppress(OSError), open(self.gen / LOG, "a", encoding="utf-8") as fh:
                    fh.write(text + "\n")

    # ---- the games seen while the guard is held

    def _sight(self, pid: int, start: str | None) -> None:
        with self._seen_lock:
            self._sighted.add((pid, start))

    def _unknown(self, why: str) -> None:
        """Something may have run that was not seen: a sighting that no launch record matches (pid 0)."""
        self._sight(0, None)
        if not self._look_failed:
            self._look_failed = True
            self.log(f"saves: could not tell what was running ({why}); counted as a game that is not this run's")

    def observe(self) -> None:
        """One look at the games running now. It raises nothing: a look that fails is remembered as one."""
        try:
            for pid, start in common.games_up():
                self._sight(pid, start)
        except Exception as exc:  # noqa: BLE001 - whatever stopped the look, it is not "no game"
            self._unknown(f"{type(exc).__name__}: {exc}")

    def game_running(self) -> bool:
        """``running``, noting what is seen: the holder's check. A check that fails reads as running."""
        self.observe()
        try:
            return self.running()
        except Exception as exc:  # noqa: BLE001
            self._unknown(f"{type(exc).__name__}: {exc}")
            return True

    def foreign(self) -> list[int]:
        """The pids of games seen that are not the recorded game of a launch of this run."""
        entries = [e for e in rr.launches(self.run_dir) if e.get("pid")]
        ours = {(e["pid"], e.get("pid_start")) for e in entries if e.get("origin") == "proven"}
        pids = {pid for pid, _start in ours}
        with self._seen_lock:
            seen = list(self._sighted)
        unproven = {e["pid"] for e in entries if e.get("origin") != "proven" and e.get("id") not in self.earlier}
        return sorted(unproven | {pid for pid, start in seen if (pid, start) not in ours and not (start is None and pid in pids)})

    def unproven(self) -> list[str]:
        """Why each recorded game of this guard's launches is not proven to be its launch's own."""
        return [f"pid {e['pid']}: {e.get('origin_why') or 'never checked'}" for e in rr.launches(self.run_dir)
                if e.get("pid") and e.get("origin") != "proven" and e.get("id") not in self.earlier]

    def _watch(self) -> None:
        while not self._stop.wait(WATCH_SECONDS):
            self.observe()
        self._watched_to_the_end = True

    def _stop_watching(self) -> None:
        """Stop the watcher; one that died, or does not stop in ``JOIN_SECONDS``, leaves what ran unknown."""
        watcher, self._watcher = self._watcher, None
        if watcher is None:
            return
        self._stop.set()
        watcher.join(JOIN_SECONDS)
        if watcher.is_alive() or not self._watched_to_the_end:
            self._unknown("the watcher did not stop" if watcher.is_alive() else "the watcher had died")

    def __enter__(self) -> SavesGuard:
        clear_closed_marker(self.saves)
        why = leftover(self.saves)
        if why:
            raise SavesError(why)
        try:
            self._start_watching()   # before the first copy: a game that comes and goes while the files are read is seen
        except RuntimeError as exc:
            raise SavesError(f"the game processes cannot be watched, so nothing was launched: {exc}", common.EXIT_IO) from exc
        try:
            up = self._game_up()
            if up:
                raise SavesError(up, common.EXIT_RUNNING)
            self._back_up()
            self.observe()
            with self._seen_lock:
                seen = sorted({pid for pid, _start in self._sighted})
            if seen:   # no game of this run can be up yet: it is the player's, and what was copied may be half of what it was writing
                raise SavesError(f"a game was seen while the files were copied (pid {', '.join(map(str, seen))}; 0 means that what was "
                                 "running could not be told)", common.EXIT_RUNNING)
        except BaseException as exc:   # nothing was launched: no backup is left open
            self._give_up()
            if isinstance(exc, (SavesError, OSError)):
                raise SavesError(f"the Saves folder was not backed up, so nothing was launched: {exc}",
                                 getattr(exc, "code", common.EXIT_IO)) from exc
            raise
        self.failed = True
        return self

    def _start_watching(self) -> None:
        self._stop, self._watched_to_the_end = threading.Event(), False
        watcher = threading.Thread(target=self._watch, name="saves-guard-watch", daemon=True)
        watcher.start()
        self._watcher = watcher

    def _abandon(self, gen: pathlib.Path, manifest: dict) -> None:
        """Close a backup under which nothing was launched, so that no later recovery offers it."""
        with contextlib.suppress(OSError):
            _close(self.saves, gen, manifest, "abandoned")

    def _give_up(self) -> None:
        """The entry failed: stop the watch, and close the backup (its marker and its lock with it) when it was already made."""
        self._stop_watching()
        if self.gen is not None:
            self._abandon(self.gen, self.manifest)
            self._held.close()
            self.gen = None

    def _back_up(self) -> None:
        saves, run_dir = self.saves, self.run_dir.resolve()
        if run_dir.is_relative_to(saves.resolve()):
            raise SavesError(f"the run folder {run_dir} is inside the Saves folder")
        if not saves.parent.is_dir():   # an empty backup of a folder that is not there would protect nothing
            raise SavesError(f"the game's documents folder {saves.parent} is not there (start the game once, or check the path)")
        if not os.path.lexists(saves):
            self.log(f"saves: there is no {saves} yet (nothing was ever saved there): nothing to copy")
        earlier = _generations(run_dir)
        previous = (earlier[-1], read_json(earlier[-1] / MANIFEST) or {}) if earlier else None
        gen = common.new_stamped_folder(run_dir / GUARD_DIR)
        held = open(gen / HELD, "a+b")   # noqa: SIM115 - held until __exit__
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)   # before the first copy: a folder without a manifest yet is at work, not damaged
            manifest = self._copy_into(gen, saves, run_dir, previous)
        except BaseException:   # nothing was launched: a folder without a manifest would read as a damaged backup
            shutil.rmtree(gen, ignore_errors=True)
            held.close()
            raise
        self.manifest = manifest
        marker = marker_path(saves)
        draft = marker.with_name(f"{marker.name}.{os.getpid()}{PART}")
        try:
            with open(draft, "w", encoding="utf-8") as fh:
                json.dump({"run_dir": str(run_dir), "generation": str(gen)}, fh)
            try:
                os.link(draft, marker)   # whole or not at all, and never over another run's
            except FileExistsError:
                raise
            except OSError:   # a filesystem with no hard links: created exclusively, then filled
                with open(marker, "x", encoding="utf-8") as fh:
                    fh.write(draft.read_text(encoding="utf-8"))
        except BaseException:   # nothing was launched
            self._abandon(gen, self.manifest)
            held.close()
            raise
        finally:
            draft.unlink(missing_ok=True)
        self.gen, self._held = gen, held
        self.log(f"saves: backed up {len(manifest['files'])} file(s) of {saves} -> {gen / FILES} (sha256 verified)")

    def _copy_into(self, gen: pathlib.Path, saves: pathlib.Path, run_dir: pathlib.Path, previous: tuple[pathlib.Path, dict] | None) -> dict:
        """The verified copies and then the manifest of one backup, in ``gen``."""
        (gen / FILES).mkdir()
        files, dirs = scan(saves)
        entries: dict[str, dict] = {}
        for rel in files:
            info = (saves / rel).stat()
            sha = sha256_file(saves / rel)
            entries[rel] = {"sha256": sha, "size": info.st_size, "mtime_ns": info.st_mtime_ns}
            if previous and self._link_unchanged(previous, rel, sha, gen / FILES / rel):
                continue
            _copy_verified(saves / rel, gen / FILES / rel, sha)
        manifest = {"schema": SCHEMA, "version": VERSION, "saves": str(saves), "taken": time.time(), "files": entries, "dirs": dirs,
                    "earlier_launches": [e.get("id") for e in rr.launches(run_dir)]}
        with open(gen / MANIFEST, "xb") as fh:
            fh.write((json.dumps(manifest, indent=1, sort_keys=True) + "\n").encode())
            fh.flush()
            os.fsync(fh.fileno())
        return manifest

    @staticmethod
    def _link_unchanged(previous: tuple[pathlib.Path, dict], rel: str, sha: str, dest: pathlib.Path) -> bool:
        """A hard link to the run's previous verified copy of the same content (backup copies are never written to), where the file system
        allows it."""
        gen, manifest = previous
        old = gen / FILES / rel
        if manifest.get("files", {}).get(rel, {}).get("sha256") != sha or not old.is_file() or sha256_file(old) != sha:
            return False
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.link(old, dest)
        except OSError:
            return False
        return True

    def leave(self) -> None:
        """What runs cannot be told: on exit nothing is judged or put back, and the backup and its marker stay for ``recover``."""
        self._left = True

    def __exit__(self, *exc: object) -> None:
        if self.gen is None:
            return
        try:
            if self._left:
                self.log(f"saves: NOT restored; the copies are in {self.gen / FILES}; recover: `{recovery_cmd(self.run_dir)}`")
            else:
                self.restore()
        except (OSError, common.HarnessError) as err:
            self.log(f"saves: NOT restored ({err}). The copies are in {self.gen / FILES}; recover: `{recovery_cmd(self.run_dir)}`")
        finally:
            try:
                self._stop_watching()
            finally:
                self._held.close()

    @property
    def earlier(self) -> set[str]:
        return set(self.manifest.get("earlier_launches", []))

    def unseen(self) -> bool:
        """Whether a launch made under this guard may have started a game that was never recorded (the ini guard keeps its backup then)."""
        return bool(unseen_launches(self.run_dir, self.earlier))

    def close_to_launches(self) -> bool:
        """Before the holder stops waiting: False while a launch of the run is outstanding; else no launch starts from here on."""
        with rr.locked(self.run_dir):
            if outstanding(self.run_dir, self.earlier) is not None:
                return False
            (self.gen / CLOSING).touch()
        return True

    def restore(self) -> None:
        with rr.locked(self.run_dir):
            (self.gen / CLOSING).touch()
            outstanding(self.run_dir, self.earlier)   # records what has ended or failed meanwhile
            unseen = unseen_launches(self.run_dir, self.earlier)
        if self.game_running():
            self.log(f"saves: NOT restored: a Civ4 game is running, and nothing is written under it. The copies are in {self.gen / FILES}; "
                     f"when the game has ended: `{recovery_cmd(self.run_dir)}`")
            return
        self._stop_watching()   # a watcher of the hold that died or hangs is known before anything is judged
        try:
            self._start_watching()   # and another one watches the hashing and the put-back
        except RuntimeError as exc:
            self._unknown(f"the watcher could not be started: {exc}")
        missing, changed, new, odd = differences(self.saves, self.manifest)
        judged: dict[str, str | None] = dict.fromkeys(missing)
        if not self.foreign():   # read after the hashing: a game seen during it counts
            judged.update(changed)
        done, failed = _put_back(self.saves, self.gen, self.manifest, judged, self.game_running, self.log)
        self.put_back = done
        _remove_half_copies(self.saves, self.gen, _half_copies(self.saves, self.gen, self.manifest, new), self.game_running, self.log)
        new = [rel for rel in new if os.path.lexists(self.saves / rel)]   # the put-back or the removal may have taken some
        for rel in new:
            self.log(f"saves: new since the launch, left in place: {rel}")
        for rel in odd:
            self.log(f"saves: not a plain file or folder, or not listable, left alone: {rel}")
        self._stop_watching()   # it has watched through the hashing and the put-back
        self.observe()
        foreign = self.foreign()   # read last: nothing but the close follows
        if foreign:
            self.left_open = not failed     # a file that could not be put back is a failure, whoever's game ran
            for why in self.unproven():
                self.log(f"saves: a game is NOT proven to be this run's ({why})")
            for rel in changed:
                if rel not in done:
                    self.log(f"saves: CHANGED and left as it is: {rel}")
            self.log(f"saves: a game that is not proven to be one of this run's launches ran (pid {', '.join(map(str, foreign))}), perhaps your "
                     f"own, so changed files are left and the backup stays OPEN. {len(changed)} changed file(s): replace them with the "
                     f"backup by `{recovery_cmd(self.run_dir)} --yes --overwrite-changed`, or keep them by the same with --keep-current "
                     "instead of --overwrite-changed")
        if failed:
            self.log(f"saves: {len(failed)} file(s) NOT put back; the copies are in {self.gen / FILES}; retry: `{recovery_cmd(self.run_dir)}`")
            return
        if foreign:
            return
        if unseen:
            self.left_open = True
            self.log(f"saves: {len(done)} file(s) put back, {len(new)} new left in place. FAILED to see a launch's game ({'; '.join(unseen)}); "
                     f"it may still come up, so the backup stays OPEN and the next launch is refused. When no game is running: "
                     f"`{recovery_cmd(self.run_dir)}`")
            return
        _close(self.saves, self.gen, self.manifest, "restored")
        self.failed = False
        self.log(f"saves: as before the launch ({len(done)} put back, {len(new)} new left in place)")


def _quiet(say: Callable[[str], None]) -> Callable[[str], None]:
    """``say`` that raises nothing (standard output gone must not stop a put-back)."""
    def safe(text: str) -> None:
        with contextlib.suppress(Exception):
            say(text)
    return safe


def recover(run_dir: pathlib.Path, *, yes: bool = False, overwrite_changed: bool = False, keep_current: bool = False, dry_run: bool = False,
            running: Callable[[], bool] | None = None, say: Callable[[str], None] = print) -> int:
    """Put back what a run that did not finish left missing or changed. Lists first; writes only with ``yes``. 0 done (or nothing to do), 3 a
    game is running or an answer is needed, 4 a live run still holds the backup, 5 a file could not be put back. The two answers about the
    changed files exclude each other: given together they are refused (usage, 2) before anything is read."""
    if overwrite_changed and keep_current:
        raise SavesError("--overwrite-changed and --keep-current say opposite things about the changed files: give one of them. Nothing was done",
                         EXIT_USAGE)
    running = running or common.game_running
    say = _quiet(say)
    run_dir = pathlib.Path(run_dir)
    found = _open_generation(run_dir)
    if found is None:
        for gen in _generations(run_dir):
            saves_dir = (read_json(gen / MANIFEST) or {}).get("saves")
            if saves_dir and not dry_run and clear_closed_marker(pathlib.Path(saves_dir), run_dir):
                say(f"saves: removed the marker of an already closed backup: {marker_path(pathlib.Path(saves_dir))}")
        say(f"saves: no open backup under {pathlib.Path(run_dir) / GUARD_DIR}; nothing to restore")
        return EXIT_OK
    gen, manifest = found
    saves = pathlib.Path(manifest["saves"])
    with rr.locked(run_dir), _lock(gen) as free:   # the record's lock throughout: no launch of this run starts meanwhile
        if not free:
            say("saves: a running harness command still holds this backup and restores it when its game has ended; nothing done")
            return EXIT_HELD
        if running():
            say("saves: a Civ4 game is running; nothing is written under it")
            return common.EXIT_RUNNING
        (gen / CLOSING).touch()   # and this lock is no live guard's (require_held)
        waiting = outstanding(run_dir, set(manifest.get("earlier_launches", [])))
        if waiting:
            say(f"saves: {waiting}; try again when it has ended. Nothing done")
            return EXIT_ASK
        missing, changed, new, odd = differences(saves, manifest)
        taken = common.fmt_time(manifest["taken"])
        say(f"saves: backup of {saves} taken {taken}, copies in {gen / FILES}")
        for rel in missing:
            say(f"saves: missing, would be put back: {rel}")
        for rel in changed:
            when = common.fmt_time((saves / rel).lstat().st_mtime)
            say(f"saves: CHANGED, last written {when}: {rel} (it may be your own later save; replaced only with --overwrite-changed)")
        parts = _half_copies(saves, gen, manifest, new)
        for rel in parts:
            say(f"saves: a half-written copy an interrupted put-back left, would be removed: {rel}")
        for rel in new:
            if rel not in parts:
                say(f"saves: new since the backup, left alone: {rel}")
        for rel in odd:
            say(f"saves: not a plain file or folder, or not listable, left alone: {rel}")
        if dry_run:
            say("saves: dry run; nothing written")
            return EXIT_OK
        if not yes:
            if not missing and not changed:
                say("saves: nothing is missing or changed; re-run with --yes to close the backup")
            else:
                say("saves: re-run with --yes to put back the missing files; add --overwrite-changed to replace the changed ones too "
                    "(their current content is kept first), or --keep-current to leave those")
            return EXIT_ASK
        judged: dict[str, str | None] = dict.fromkeys(missing)
        if overwrite_changed:
            judged.update(changed)
        done, failed = _put_back(saves, gen, manifest, judged, running, say)
        _remove_half_copies(saves, gen, parts, running, say)
        if failed:
            return common.EXIT_IO
        if changed and not overwrite_changed and not keep_current:
            say(f"saves: {len(changed)} changed file(s) were left as they are and the backup stays open: decide with --overwrite-changed or "
                "--keep-current (with --yes)")
            return EXIT_ASK
        _close(saves, gen, manifest, "recovered")
        say(f"saves: recovery done ({len(done)} put back); the backup stays in {gen}")
        return EXIT_OK

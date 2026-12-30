"""Launch the game of a profile run through civ4ml-manager's ``launch`` and hold the ini until it has ended (CEF-007 item 5 step 6).

The game is started by the manager (owner decision, 2026-12-13, "Harness uses manager launch"); this helper keeps everything but the start
itself, as a guard around one ``civ4ml-manager launch --profile test-<runid> --store S --game-dir G [--mod M] [--load-save COPY]
[--launch-anyway] --json`` call:

* **Before the call.** The run folder (``--run-dir D``, a ``civ4-test profile apply`` run) must still hold its run lock, and
  ``launch_hold.start_game`` checks it again (the lock must name this run's id: that is what makes a launch the run's own; the harness
  checks no approval); the game must be
  down; ``status --json`` must show the run's profile applied with its digest and
  an empty ``drift`` (otherwise nothing is launched); the ``CivilizationIV.ini`` guard backs the ini up and sets the autosave interval to 0 and each
  ``--ini-set`` key; the whole ``Saves`` folder is copied into D and verified first (``saves_guard``; no copy, no launch); for ``--load-save FILE`` a verified copy is made in ``--save-copy-dir`` (the copy is made in its ``civml saves`` subfolder, which the harness creates; outside the
  installed mod, the game folder and every git work tree; the save itself is never moved or written).
* **The call.** The argument route only (``--route ini`` would edit the file the guard holds). ``--launch-anyway`` is passed only when the
  run's first ``profile apply`` recorded it in ``run.json`` (CEF-007 item 9). On ``launch-warnings`` the findings are saved in D
  (``launch-findings.json``) and, without that flag, the run stops. On ``needs-confirmation`` the plan is saved and the run stops: a plan is
  confirmed only through ``profile apply``, never through ``launch``. Any other refusal stops with its document verbatim.
* **A game that is not proven to be this launch's** (``own_game``): said at once with its pid, the reason and what to do; nothing is sent to it.
  The command stays only to keep the ini from being written under it, puts the ini and missing saves back when it has ended, leaves changed
  saves and the ``Saves`` backup as they are, and exits 4.
* **After ``started``.** The manager returns once the launcher is started; the harness waits on its own game check (the image match of
  ``civ4-test status``, never a name search) for the game process, records its pid in D (``run-game.json``, the quit and escalation rules
  use it), holds the ini until every recorded launch has ended and no game has run for ``--settle`` seconds (a Load-a-Mod restart leaves a gap), restores it, puts back every
  file of ``Saves`` that went missing or changed (naming each; new files stay) and checks the save copy unchanged.

Other modes: ``--profile-listing`` (read only: the profile folder's hashes and stats), ``--restore-ini [--yes]`` (recovery: the
newest ``*-pre-saves-hold`` backup that this run made back into the ini after it did not finish; refuses while a game runs, and exits 4 for a run folder that records no backup while one is
beside the ini), ``--dry-run`` (resolve and
check everything, print the manager call, start nothing), ``--restore-saves [--yes] [--overwrite-changed | --keep-current]``
(recovery of the ``Saves`` folder from the run folder's copy; see ``saves_guard``).

The ini and the signals: a SIGTERM or Ctrl-C while the game runs does not stop the game and does not restore the ini under it; the helper
says so and keeps waiting. Only a SIGKILL of the helper leaves the autosave edit, the ini backup and the open ``Saves`` backup behind; ``--restore-ini`` and
``--restore-saves`` finish that.
Never stops, signals or attaches to the game. Standard library only.

**Exit codes** (a launch that ran): 0 the game ended and the ini is back; 18 the game ended and the ini is back, but the newest loader
session log written since the launch lacks ``ledger: clean-exit marked=1`` (a crash; reported as "game ended without a clean exit"; a
non-zero crash-ledger slot is named as supporting evidence; no loader log written since the launch is "unknown" and not flagged); 7 no
game process appeared; 4 refused (also a changed save copy, and a game that is not proven to be this launch's); 3 a game is running; 5 the ini or the Saves folder was not restored, or a file error; 2 usage;
6 the manager's contract broke.

Usage:  civ4-test launch-hold --run-dir D [--no-mod | --mod NAME] [--ini-set S.K=V ...]
                              [--load-save FILE --save-copy-dir DIR] [--settle N] [--dry-run]
        civ4-test launch-hold --run-dir D --profile-listing
        civ4-test launch-hold --run-dir D --restore-ini [--yes]
        civ4-test launch-hold --run-dir D --restore-saves [--yes] [--overwrite-changed | --keep-current]
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder

import common  # noqa: E402
import config  # noqa: E402
import launch as L  # noqa: E402
import loader_logs  # noqa: E402
import manager as mgr  # noqa: E402
import mods  # noqa: E402
import own_game  # noqa: E402
import profile_run as pr  # noqa: E402
import recovery  # noqa: E402
import run_lock  # noqa: E402
import run_record as rr  # noqa: E402
import saves  # noqa: E402
import saves_guard as SG  # noqa: E402
from recovery import ini_backups as backups  # noqa: E402

INI_HIDE_PYTHON_EXCEPTIONS = "CONFIG.HidePythonExceptions=1"   # no modal Python error popup stalls an unattended start
INI_LOGGING = "DEBUG.LoggingEnabled=1"                          # the GOG ini ships with logging off; PythonDbg.log needs it
BACKUP_TAG = recovery.INI_TAG
EXIT_REFUSED = L.EXIT_REFUSED
EXIT_RUNNING = common.EXIT_RUNNING
EXIT_IO = common.EXIT_IO
EXIT_LAUNCH = L.EXIT_LAUNCH
EXIT_INI_NOT_RESTORED = L.EXIT_IO
EXIT_CONTRACT = pr.EXIT_CONTRACT
EXIT_UNCLEAN = 18   # the game ended, the ini was restored, but the loader's session log has no clean-exit line (a crash)
LOG_NAME = "launch_hold.log"
BLIND_SECONDS = 120.0   # an unreadable process table for this long ends the wait, with nothing restored
SETTLE_SECONDS = 45.0   # no game for this long, as `civ4-test status` reads it, before the ini is put back
GAME_WAIT_SECONDS = L.GAME_WATCH_SECONDS


class Stop(Exception):
    def __init__(self, message: str, code: int = EXIT_REFUSED) -> None:
        super().__init__(message)
        self.code = code


class NotOurGame(Stop):
    """The game that came up after the launch is not proven to be the launch's own (``own_game``): the run stops and leaves it alone."""


class Signals:
    """The signals this helper catches while the game runs. A handler only records that one arrived (a count and the
    name); it raises nothing, so no second signal can unwind past a live game, and it blocks nothing, so the game
    does not inherit a blocked signal mask (a caught handler is reset to the default across exec; a mask is not)."""

    NAMES = {signal.SIGTERM: "SIGTERM", signal.SIGHUP: "SIGHUP", signal.SIGINT: "Ctrl-C"}

    def __init__(self) -> None:
        self.count = 0
        self.last = ""
        self._old: dict[int, object] = {}

    def _handler(self, signum: int, _frame: object) -> None:
        self.count += 1
        self.last = self.NAMES.get(signum, str(signum))

    def install(self) -> None:
        for sig in self.NAMES:
            self._old[sig] = signal.signal(sig, self._handler)

    def restore(self) -> None:
        for sig, old in self._old.items():
            signal.signal(sig, old)  # type: ignore[arg-type]
        self._old.clear()


class Note:
    """Each line to the run folder's ``launch_hold.log`` (and, with ``echo``, to standard output)."""

    def __init__(self, run_dir: pathlib.Path, echo: bool = False) -> None:
        self.run_dir = run_dir
        self.echo = echo

    def __call__(self, text: str) -> None:
        if self.echo:
            print(text)
        try:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            with open(self.run_dir / LOG_NAME, "a", encoding="utf-8") as fh:
                fh.write(time.strftime("%H:%M:%S ") + text + "\n")
        except OSError:
            pass


# ------------------------------------------------------------------------------------------------------------------ pieces


@dataclasses.dataclass
class LoadPlan:
    """The `--load-save` part of a launch, resolved read only: the owner's save, the copy the game loads and its sha256."""

    src: pathlib.Path
    copy: pathlib.Path
    sha: str


def ini_path(st: mgr.InstallStatus) -> pathlib.Path:
    """The ``CivilizationIV.ini`` the guard holds: the install's documents folder as the manager reports it."""
    if st.docs_dir is None:
        raise Stop("the manager's status names no documents folder for this install (install.docs_dir): the ini cannot be guarded; "
                   "nothing was launched")
    return st.docs_dir / "CivilizationIV.ini"


def save_copy_dir_problem(cdir: pathlib.Path, game_dir: pathlib.Path | None) -> str | None:
    """Why ``cdir`` may not be the save-copy folder, or None: the one forbidden list (the game folder, every protected root, the installed
    mod) given to ``saves.copy_dir_problem``. ``plan_load`` asks it at the launch; ``pack_phase5``'s preflight asks it before any profile
    is applied, so a bad folder is refused up front and not at the first launch that loads a save. ``game_dir`` None (a dry run that could
    not resolve the game folders) leaves the game folder out of the list."""
    forbidden = [] if game_dir is None else [game_dir]
    forbidden.extend(config.protected_roots())
    given = config.mod_root(None)
    if given is not None:
        forbidden.append(given)
    return saves.copy_dir_problem(cdir, forbidden)


def plan_load(load_save: str, save_copy_dir: str | None, run: pr.Run, work: pathlib.Path) -> LoadPlan:
    """Resolve ``--load-save`` (read only, nothing is copied): the save exists, the copy folder is set and is outside the
    game folder, the installed mod, every protected root and every git work tree. The copy goes in the folder's ``civml saves`` subfolder
    (``saves.copy_path``): the space the game's /FXSLOAD word needs is the harness's, not the operator's. The manager maps the copy to the game's path and
    refuses one it cannot carry (``load-save-unusable``)."""
    src = pathlib.Path(os.path.abspath(load_save))
    if not src.is_file():
        raise Stop(f"--load-save: save not found: {src}", EXIT_IO)
    cdir = config.save_copy_dir(save_copy_dir)
    if cdir is None:
        raise Stop("--load-save needs --save-copy-dir (or CIV4_SAVE_COPY_DIR, or `save_copy_dir` under [paths])", L.EXIT_USAGE)
    problem = save_copy_dir_problem(cdir, run.target.game_dir)
    if problem:
        raise Stop(f"save-copy folder refused: {problem}")
    try:
        sha = saves.expected_save_sha(src, work)
    except OSError as exc:
        raise Stop(f"--load-save: cannot read {src}: {exc.strerror or exc}", EXIT_IO) from exc
    copy = saves.copy_path(cdir, src.name)
    problem = saves.fxsload_path_problem(copy)
    if problem:
        raise Stop(f"save-copy path refused: {problem}")
    return LoadPlan(src, copy, sha)


def check_save_copy(load: LoadPlan) -> str:
    """The refusals ``saves.prepare_save_copy`` would make, read only. Returns what a real run would do; raises Stop."""
    try:
        if saves.sha256_file(load.src) != load.sha:
            raise Stop(f"{load.src} does not match its expected sha256 (the make-save record); not copied")
        part = load.copy.parent / (load.src.name + saves.PART_SUFFIX)
        if os.path.lexists(load.copy):
            if load.copy.is_file() and not load.copy.is_symlink() and saves.sha256_file(load.copy) == load.sha:
                return "reused (an existing copy with the same sha256)"
            raise Stop(f"{load.copy} exists and does not match {load.src} (sha256); it is never overwritten")
        if os.path.lexists(part):
            raise Stop(f"{part} exists (an unfinished copy from an earlier run?); remove it by hand")
    except OSError as exc:
        raise Stop(f"cannot read the save or its copy: {exc.strerror or exc}", EXIT_IO) from exc
    return "new copy"


def parse_ini_sets(items: list[str]) -> list[tuple[str, str, str]]:
    """`SECTION.KEY=VALUE` strings to (section, key, value); ValueError on one that is not of that form."""
    out = []
    for item in items:
        left, sep, value = item.partition("=")
        section, dot, key = left.partition(".")
        if not (sep and dot and section and key and re.fullmatch(r"[A-Za-z0-9_]+", key) and re.fullmatch(r"[A-Za-z0-9_ ]+", section)):
            raise ValueError(f"--ini-set wants SECTION.KEY=VALUE, got {item!r}")
        out.append((section, key, value))
    return out


def edit_run_ini(original: bytes | None, sets: list[tuple[str, str, str]]) -> tuple[str, dict[str, str]]:
    """The ini text for this run: the autosave interval 0 (added when missing; the saves are protected by ``saves_guard``, not by this) and each `sets` key replaced (each must exist).
    Raises `L.RunError` when a key is not in the ini, before anything is written."""
    section, values = L.AUTOSAVE_OFF
    text, changed = L.edit_ini((original or b"").decode("latin-1"), section, values, add_missing=True)
    # No modal Python error popup in a run: a mod's own error (the options screen's refresh, which the engine calls on every
    # resolution or anti-aliasing change when that screen was never opened) must reach PythonErr.log, never a window that stalls the
    # run. An explicit `--ini-set CONFIG.HidePythonExceptions=0` (a test about the popup) wins.
    hide_sec, _dot, hide_key = INI_HIDE_PYTHON_EXCEPTIONS.partition("=")[0].partition(".")
    if not any(s.upper() == hide_sec.upper() and k.lower() == hide_key.lower() for s, k, _v in sets):
        text, got = L.edit_ini(text, hide_sec, {hide_key: INI_HIDE_PYTHON_EXCEPTIONS.partition("=")[2]}, add_missing=True)
        changed.update({f"{hide_sec}.{k}": v for k, v in got.items()})
    for sec, key, value in sets:
        text, got = L.edit_ini(text, sec, {key: value})
        changed.update({f"{sec}.{k}": v for k, v in got.items()})
    return text, changed


def hold_until_gone(running: Callable[[], bool], say: Callable[[str], None], sleep: Callable[[float], None] = time.sleep,
                    now: Callable[[], float] = time.monotonic, settle: float = SETTLE_SECONDS, poll: float = 1.0,
                    signals: Signals | None = None, waiting: Callable[[], str | None] = lambda: None,
                    had_game: Callable[[], bool] = lambda: True, may_end: Callable[[], bool] = lambda: True,
                    run_dir: str | os.PathLike[str] = "<the run folder>", blind: Callable[[], str | None] = lambda: None) -> str | None:
    """Keep holding until no launch of the run is outstanding and no game runs or lingers. ``waiting`` names what is still waited for (a
    relaunch that was announced, a launch whose game is not seen), decided by recorded events (``saves_guard.outstanding``), and ``may_end``
    is asked last: False (a launch began meanwhile) keeps holding.

    ``settle`` covers one case only, a game that ends and starts itself again (Load a Mod): the exe is relaunched with a new pid, and whether
    a launcher or supervisor names it throughout the gap (``lingering``) has not been observed. So once a game has been up, the quiet must
    last `settle` seconds; a game seen again resets it. With no game ever up there is nothing to restart, and nothing is timed. A signal that
    arrives meanwhile is told and does not end the wait. Never signals anything.

    ``blind`` says why nothing can be told about any game (``common.table_unreadable``). ``running`` is then true for that reason alone, so
    after ``BLIND_SECONDS`` of it without a break the wait is given up and the reason returned: the caller restores nothing. None when the
    wait ended because no game is up."""
    blind_since: float | None = None
    quiet_since: float | None = None
    told = False
    seen = 0
    game_was_up = False
    said = None
    while True:
        if signals is not None and signals.count != seen:
            seen = signals.count
            say(f"{signals.last} received ({seen} so far) while the game may run: the game is NOT stopped and the ini is NOT restored "
                "under it; the ini is restored when no game has run for the settle time (a SIGKILL of this helper skips that; then, "
                f"{recovery.launch_steps(run_dir)})")
        up = running()
        lost = blind()
        if lost is None:
            blind_since = None
        elif blind_since is None:
            blind_since = now()
        elif now() - blind_since >= BLIND_SECONDS:
            return f"{lost}, for {now() - blind_since:.0f} s"
        if up:
            game_was_up = True
            if quiet_since is not None and not told:
                say(f"a game process is up again after {now() - quiet_since:.0f} s (a restart): still holding the ini")
                told = True
            quiet_since = None
        elif (why := waiting()) is not None:
            if why != said:
                say(f"no game running; still holding: {why}")
                said = why
            quiet_since = None
        elif not (game_was_up or had_game()):
            if may_end():
                return None
        elif quiet_since is None:
            quiet_since = now()
        elif now() - quiet_since >= settle:
            if may_end():
                return None
            quiet_since = None
        sleep(poll)


def leftover_ini_problem(run_dir: pathlib.Path, ini: pathlib.Path) -> str | None:
    """Why no launch may start beside the ini backups that are there, or None: a new backup of an edited ini would bury the real one."""
    left = backups(ini)
    if not left:
        return None
    try:
        mine = recovery.run_ini_backups(run_dir, ini)
    except recovery.IniRecordError as exc:
        return f"a {BACKUP_TAG} ini backup is left beside {ini.name} and whose it is cannot be told: {exc}"
    others = [b for b in left if b not in mine]
    said = []
    if mine:
        said.append(f"a {BACKUP_TAG} ini backup is left beside {ini.name} ({', '.join(b.name for b in mine)}): an earlier launch of this run "
                    f"did not finish, and the ini may still carry its edits. Recover first, {recovery.launch_steps(run_dir)}")
    if others:
        said.append(recovery.by_hand(ini, others))
    return "; ".join(said) + " (backups of other tools or tags are ignored: never touched)"


def restore_ini(ini: pathlib.Path, run_dir: pathlib.Path, yes: bool, running: Callable[[], bool], say: Callable[[str], None] = print,
                dry_run: bool = False) -> int:
    """Recovery after a run that did not finish: the bytes of the newest backup that run made back into the ini; another run's backup is named
    and left. Refuses while a game runs and without `yes` (it lists first). The backup is removed only after the restored ini reads back equal. What the ini holds now, when it
    differs, is first copied to a new file that is named (it may be settings the player saved since; what the run wrote is not known here);
    without that copy nothing is restored."""
    try:
        found = recovery.run_ini_backups(run_dir, ini)
    except recovery.IniRecordError as exc:
        say(f"NOT restored: {exc}, so which backup is this run's is not known; nothing was touched")
        return EXIT_IO
    others = [b for b in backups(ini) if b not in found]
    if others and not os.path.lexists(run_dir / recovery.INI_RECORD):
        say(f"NOT restored: this run folder has no record of its ini backups ({recovery.INI_RECORD}: the run was begun before runs recorded "
            f"them, or made none), so no backup can be shown to be this run's and none is put back. Found beside {ini}: "
            f"{', '.join(b.name for b in others)}. Compare by hand: each against {ini.name}, apart from what a launch sets (AutoSaveInterval = 0 "
            f"and the run's --ini-set keys); copy back what you want into {ini.name}, then move that backup out of the folder")
        return EXIT_REFUSED
    if others:
        say("left alone: " + recovery.by_hand(ini, others))
    if not found and not ini.parent.is_dir():
        if os.path.lexists(run_dir / recovery.INI_RECORD):
            say(f"NOT restored: the documents folder {ini.parent} is not there, though this run recorded ini backups in it "
                f"({recovery.INI_RECORD}); nothing was compared or touched")
            return EXIT_IO
        say(f"no documents folder at {ini.parent} (the game was never started): no ini to restore")
        return 0
    if not found:
        say(f"no {BACKUP_TAG} backup of this run beside {ini}; nothing to restore")
        return 0
    newest = found[-1]
    say(f"would put the bytes of {newest.name} back into {ini.name}" + (f" ({len(found) - 1} older backup(s) are left alone)"
                                                                      if len(found) > 1 else ""))
    if running():
        say("a Civ4 game is running (it rewrites the ini when it exits); not restoring")
        return EXIT_RUNNING
    if dry_run:
        say("dry run: the ini and its backup are left as they are")
        return 0
    if not yes:
        say("re-run with --yes to do it")
        return 3
    data = newest.read_bytes()
    try:
        now = ini.read_bytes() if os.path.lexists(ini) else data
        if now != data:
            say(f"{ini.name} differs from the backup (settings you saved since, or only the run's own edits): that content is kept in "
                f"{common.keep_copy(ini, now)}")
    except OSError as exc:
        say(f"NOT restored: what {ini} holds now could not be copied first ({exc}); it and the backup {newest.name} are left as they are")
        return EXIT_IO
    L.atomic_write(ini, data, mode_from=newest)
    if ini.read_bytes() != data:
        say(f"the ini does not read back equal; the backup {newest.name} is kept")
        return EXIT_IO
    newest.unlink()
    say(f"restored {ini.name}; removed {newest.name}")
    return 0


def save_json(path: pathlib.Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def describe_findings(findings) -> str:
    """One line per finding of a launch-warnings refusal, ``module: reason``. The reasons are an open list (CMM-011 A.6): a reason this
    harness has not met (``sidecar-unreadable`` came later than the first three) is shown as it is, and a finding of an unexpected shape too."""
    if not isinstance(findings, list) or not findings:
        return "no findings listed"
    out = []
    for f in findings:
        if isinstance(f, dict):
            out.append(f"{f.get('module') or '?'}: {f.get('reason') or '?'}" + (f" (requires {f['required']})" if f.get("required") else ""))
        else:
            out.append(repr(f)[:80])
    return "; ".join(out)


def start_game(run: pr.Run, client: mgr.Manager, mod: str | None, load_copy: pathlib.Path | None,
               note: Callable[[str], None], wait: float = GAME_WAIT_SECONDS) -> int | None:
    """The one place the harness starts the game: ``civ4ml-manager launch`` for the run's profile, then the game's pid recorded from the
    harness's own game check. Returns the pid, or None when no game appeared within ``wait`` seconds. Raises ``NotOurGame`` when the game that
    came up is not proven to be this launch's (``saves_guard.judge_game``): no caller gets a pid to drive or end, and each leaves the ini and
    the Saves backup as they are while that game runs. Raises Stop on a refusal (each
    reaction of CMM-011 Appendix A.6), after saving what the reply carried in the run folder. Starts nothing unless the run lock is held by
    this run's id: a run that has ended, or one whose lock another run holds, launches nothing. Nor does it start anything unless a
    ``saves_guard.SavesGuard`` of this run is held (the caller enters one before its ini guard)."""
    try:
        pr.check_lock_is_ours(run)
    except pr.RunError as exc:
        raise Stop(str(exc), exc.code) from exc
    if load_copy is not None:
        bad = saves.fxsload_path_problem(load_copy)   # the game's requirement, checked where it applies
        if bad:
            raise Stop(f"save-copy path refused: {bad}")
    launch_anyway, anyway = run.launch_anyway, False   # the manager's override only for a run started with it (CEF-007 item 9)
    for _attempt in (1, 2):
        launched = time.time()
        try:   # no launch without a held Saves backup; recorded so its holder waits for how it ends (saves_guard)
            launch_id = SG.begin_launch(run.run_dir, os.getpid(), launched)
        except SG.SavesError as exc:
            raise Stop(str(exc), exc.code) from exc

        def ended(state: str, why: str = "") -> None:
            rr.update_launch(run.run_dir, launch_id, ("asked",), state=state, why=why)

        try:
            reply = client.launch(run.profile, run.target.store, run.target.game_dir, mod=mod, load_save=load_copy, launch_anyway=anyway)
        except mgr.ContractError as exc:
            ended("failed", "the manager's reply broke its contract")
            raise Stop(str(exc), EXIT_CONTRACT) from exc
        except mgr.ManagerError as exc:
            ended("failed", "the manager call failed")
            raise Stop(str(exc), EXIT_REFUSED) from exc
        if reply.exit == mgr.EXIT_DONE:
            save_json(run.run_dir / "launch-started.json", reply.out)
            note(f"civ4ml-manager launch: started (profile {mgr.profile_ref(reply).get('name')}, applied by the launch: "
                 f"{(reply.out or {}).get('applied')}); waiting for the game process")
            replied = time.time()
            rr.update_launch(run.run_dir, launch_id, ("asked",), wait_from=replied)
            found = L.watch_game(run.run_dir, os.getpid(), launched, timeout=wait, log=note)
            if not found:
                ended("failed", f"no game that started after the launch appeared in {wait:.0f} s")
                return None
            SG.judge_game(run.run_dir, launch_id, mod, load_copy.name if load_copy else None, replied)
            try:
                rec = rr.read_game(run.run_dir)
            except rr.UnprovenGame as exc:
                raise NotOurGame(str(own_game.NotOwnGame(str(exc), run.run_dir)), own_game.EXIT_NOT_OWN) from exc
            except rr.RunRecordError as exc:
                raise Stop(str(exc), exc.code) from exc
            if rec is None:
                raise Stop(f"{rr.game_path(run.run_dir)} does not hold the game that was just recorded and judged", EXIT_IO)
            return int(rec["pid"])
        ended("refused")   # any other reply: nothing was started
        if reply.exit == mgr.EXIT_CONFIRM:
            save_json(run.run_dir / "launch-needs-confirmation.json", reply.out)
            raise Stop(f"civ4ml-manager launch: needs-confirmation ({reply.reason}): the folder is not the run's applied profile, so its own "
                       "apply did not hold; nothing is confirmed through launch and nothing was started (the plan is saved in "
                       "launch-needs-confirmation.json)")
        if reply.exit == mgr.EXIT_REFUSED and reply.reason == "launch-warnings":
            findings = (reply.err or {}).get("findings") or []
            save_json(run.run_dir / "launch-findings.json", findings)
            rows = (reply.err or {}).get("detail") or []
            applied_first = ""
            if any(isinstance(r, dict) and r.get("label") == "applied" for r in rows):
                # the manager applied the named profile before it stopped (CMM-011 A.6): the folder changed, nothing started. The profile it
                # applied is the run's own, so `civ4-test profile restore` takes the folder back as after any other stop.
                applied_first = (f" The manager applied the profile before it stopped: the game folder holds the run's test profile "
                                 f"{run.profile} and nothing was started; `civ4-test profile restore` ends the run as usual.")
                note("civ4ml-manager launch: launch-warnings after the manager applied the profile before it stopped" + applied_first)
            if launch_anyway and not anyway:
                note(f"civ4ml-manager launch: launch-warnings ({describe_findings(findings)}); the findings are saved in "
                     "launch-findings.json, and this run was started with "
                     "--launch-anyway: launching again with --launch-anyway")
                anyway = True
                continue
            raise Stop(f"civ4ml-manager launch: launch-warnings ({describe_findings(findings)}; saved in launch-findings.json); this run was not started "
                       "with --launch-anyway, so it stops." + applied_first + " Document: " + reply.refusal_text())
        if reply.exit == mgr.EXIT_REFUSED:
            word = reply.reason
            if word == "game-running":
                raise Stop("civ4ml-manager launch: game-running; the run stops and never hides the game. Document: "
                           + reply.refusal_text(), EXIT_RUNNING)
            hint = {"stored-mod-argument": "a stored launcher setting is the owner's to change",
                    "stored-load-save-argument": "a stored launcher setting is the owner's to change",
                    "load-save-unusable": "the save cannot be loaded at launch: fall back to the operator's Load Game"}.get(word, "")
            raise Stop(f"civ4ml-manager launch refused ({word}){': ' + hint if hint else ''}. Document: {reply.refusal_text()}")
        raise Stop(f"civ4ml-manager launch: usage error: {reply.usage}", L.EXIT_USAGE)
    raise Stop("civ4ml-manager launch: launch-warnings again after --launch-anyway")


@dataclasses.dataclass
class Ready:
    """What a launching command of a profile run has checked before it touches the ini: the install's status and the ini the guard holds."""

    status: mgr.InstallStatus
    ini: pathlib.Path

    def compatdata(self) -> pathlib.Path | None:
        """The folder holding the prefix's ``pfx/drive_c`` (Steam's compatdata/<appid>; a Heroic prefix holds a ``pfx`` link to itself)."""
        prefix = self.status.prefix
        if prefix is None:
            return None
        return prefix.parent if prefix.name == "pfx" else prefix


def prepare(run: pr.Run, client: mgr.Manager) -> Ready:
    """The checks before a launch of the run's game (launch-hold, make-save, probe-load): the run still holds its lock, the game is down,
    and ``status --json`` shows the run's profile applied with its digest and no drift. Raises Stop; nothing is written."""
    try:
        pr.check_lock_is_ours(run)
    except pr.RunError as exc:
        raise Stop(str(exc), exc.code) from exc
    up = common.game_up()
    if up:
        raise Stop(up, EXIT_RUNNING)
    why = pr.check_run_applied(run, client)
    if why:
        raise Stop("the run's profile is not the one in place: " + "; ".join(why) + f". Apply it first (`civ4-test profile apply "
                   f"--run-dir {run.run_dir} ...`); nothing was launched")
    st = pr.status_of(client, run.target)
    return Ready(st, ini_path(st))


# ------------------------------------------------------------------------------------------------------------------ main


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="civ4-test launch-hold", description=__doc__.split("\n\n")[0])
    ap.add_argument("--run-dir", type=pathlib.Path, required=True, help="the profile run's folder (`civ4-test profile apply`)")
    ap.add_argument("--mod", help="the mod folder to launch (default: the mod target's own, see harness/mods.py)")
    ap.add_argument("--no-mod", action="store_true", help="no mod argument: the unmodded game")
    ap.add_argument("--ini-set", action="append", default=[], metavar="SECTION.KEY=VALUE")
    ap.add_argument("--load-save", metavar="FILE", help="load this save at launch (the manager's --load-save, with a verified copy)")
    ap.add_argument("--save-copy-dir", metavar="DIR", help="the folder a verified copy of the save goes in (in its `civml saves` subfolder, made when needed)")
    ap.add_argument("--profile-listing", action="store_true", help="print the profile listing and stop; read only")
    ap.add_argument("--manager-bin")
    ap.add_argument("--settle", type=float, default=SETTLE_SECONDS, help="seconds with no game before the ini is restored (default %(default)s)")
    ap.add_argument("--dry-run", action="store_true", help="check everything and print the manager call; copy, edit and start nothing")
    ap.add_argument("--restore-ini", action="store_true")
    ap.add_argument("--restore-saves", action="store_true", help="recovery of the Saves folder after a run that did not finish")
    ap.add_argument("--overwrite-changed", action="store_true", help="with --restore-saves --yes: also replace files that differ from the backup")
    ap.add_argument("--keep-current", action="store_true", help="with --restore-saves --yes: leave files that differ and close the backup")
    ap.add_argument("--yes", action="store_true")
    return ap


def main(argv: list[str] | None = None, run_cmd: mgr.Runner = subprocess.run) -> int:
    opts = build_parser().parse_args(argv)
    run_dir = pathlib.Path(os.path.abspath(opts.run_dir))
    note = Note(run_dir)
    code = 1   # what an exception nobody caught exits with
    try:
        code = _command(opts, run_dir, note, run_cmd)
    finally:   # last of all, after the guards have left: a session that is resumed later reads from it how this command ended
        try:
            rr.record_hold_exit(run_dir, code)
        except OSError as exc:   # no code is read as a failure (guided.runner.earlier_helper_ended)
            note(f"the exit code {code} could not be recorded in {rr.GAME_NAME}: {exc}")
    return code


def _command(opts: argparse.Namespace, run_dir: pathlib.Path, note: Note, run_cmd: mgr.Runner) -> int:
    try:
        ini_sets = parse_ini_sets(opts.ini_set)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return L.EXIT_USAGE

    def stop(exc: Exception, code: int) -> int:
        note(f"STOP: {exc}")
        print(f"launch_hold.py: STOP: {exc}", file=sys.stderr)
        return code

    if opts.restore_saves:   # needs only the run folder: the backup names the Saves folder it was made from
        try:
            return SG.recover(run_dir, yes=opts.yes, overwrite_changed=opts.overwrite_changed, keep_current=opts.keep_current,
                              dry_run=opts.dry_run)
        except (common.HarnessError, OSError) as exc:
            return stop(exc, getattr(exc, "code", EXIT_IO))
    try:
        run = pr.Run.load(run_dir)
        client = pr.run_manager(run, opts.manager_bin, note, run_cmd)
        if opts.profile_listing:   # read only: no game check, nothing written
            try:
                print("\n".join(L.profile_listing(ini_path(pr.status_of(client, run.target)).parent)))
            except common.HarnessError as exc:
                return stop(exc, exc.code)
            return 0
        if opts.restore_ini:
            present, lock = run_lock.read_lock(run.root)
            if present and (lock is None or lock.get("run_id") != run.run_id):
                holder = "cannot be read" if lock is None else f"is held by run {lock['run_id']} ({lock.get('run_dir')})"
                raise Stop(f"the run lock {run_lock.lock_path(run.root)} {holder}, not by this run: the ini is left alone, as that run's launch "
                           "may be using it. Finish that run first, or ask the owner", EXIT_REFUSED)
            return restore_ini(ini_path(pr.status_of(client, run.target)), run.run_dir, opts.yes, common.game_running, dry_run=opts.dry_run)
        ini = prepare(run, client).ini
        mod = None if opts.no_mod else (opts.mod or mods.current().mod_name or None)
        load = plan_load(opts.load_save, opts.save_copy_dir, run, config.work_dir()) if opts.load_save else None
    except (Stop, pr.RunError) as exc:
        return stop(exc, exc.code)
    except config.ConfigError as exc:
        return stop(exc, L.EXIT_USAGE)
    problem = leftover_ini_problem(run.run_dir, ini)
    if problem:
        return stop(Stop(problem), EXIT_REFUSED)
    call = ["launch", "--profile", run.profile, "--store", run.target.store, "--game-dir", str(run.target.game_dir)]
    call += (["--mod", mod] if mod else []) + (["--load-save", str(load.copy)] if load else [])
    if opts.dry_run:
        print("launch_hold.py: DRY RUN -- copies nothing, edits no ini, starts nothing.")
        if load is not None:
            try:
                what = check_save_copy(load)
            except Stop as exc:
                return stop(exc, exc.code)
            print(f"save: {load.src} (sha256 {load.sha[:12]}...) -> copy {load.copy}: {what}")
        print("ini guarded: " + str(ini))
        print(f"saves guarded: {ini.parent / 'Saves'} (copied into the run folder first, put back after the game)")
        why = SG.leftover(ini.parent / "Saves")
        if why:
            print("a real run would STOP: " + why)
        print("launch: civ4ml-manager " + " ".join(L.shq(a) for a in call) + (" [--launch-anyway on launch-warnings]" if run.launch_anyway else "")
              + " --json")
        return 0
    note(f"launching profile {run.profile} ({run.target.store}; game dir {run.target.game_dir.name}; mod {mod or 'none'})")
    if load is not None:
        try:
            saves.prepare_save_copy(load.src, load.sha, load.copy.parent, note)   # exclusive, verified, never overwrites
        except (common.HarnessError, OSError) as exc:
            msg = str(exc) if isinstance(exc, common.HarnessError) else f"cannot copy the save: {exc.strerror or exc}"
            return stop(Stop(msg), getattr(exc, "code", EXIT_IO))
        note(f"--load-save: {load.src.name} (sha256 {load.sha[:12]}...) as the copy {load.copy}")
    sig = Signals()
    pid: int | None = None
    signalled_early = False
    guard: L.IniGuard | None = None
    stopped: Exception | None = None
    given_up: str | None = None
    started_at = time.time()

    def tell(text: str) -> None:   # what happens to the player's saves is said on the console too, not only in the log
        note(text)
        print("launch_hold.py: " + text, flush=True)

    saves_guard = SG.SavesGuard(ini.parent / "Saves", run.run_dir, tell)
    try:
        with saves_guard, L.IniGuard(ini, tag=BACKUP_TAG, log=note, keep_backup=saves_guard.unseen, foreign=saves_guard.foreign, tell=tell,
                                     run_dir=run.run_dir) as guard:
            text, changed = edit_run_ini(guard.original, ini_sets)
            guard.write(text.encode("latin-1"))
            note("ini for this run (restored when the game ends): " + ", ".join(f"{k}={v}" for k, v in changed.items()))
            sig.install()  # flag-only handlers; no mask is touched
            signalled_early = bool(sig.count)   # no return here: the exit code is read after the guards have left
            if signalled_early:
                note(f"{sig.last} received before the launch; not starting the game")
            else:
                try:
                    pid = start_game(run, client, mod, load.copy if load else None, note)
                except NotOurGame as exc:   # said at once; this command only holds the ini until that game has ended, as it must not write under it
                    stopped = exc
                    tell(f"STOP: {exc}")
                    tell("this command touches nothing while that game runs; it puts the ini back when it has ended, and then exits "
                         f"{exc.code}")
                if stopped is not None:
                    pass
                elif pid is None:
                    note("FAILED: no game process appeared after the launcher was started; the ini is put back once nothing is running, and the "
                         "Saves backup stays open")
                else:
                    note(f"the run's game: pid {pid}")
                given_up = hold_until_gone(saves_guard.game_running, note, settle=opts.settle,
                                poll=1.0 if opts.settle >= 4 else max(0.01, opts.settle / 4), signals=sig,
                                waiting=lambda: SG.outstanding(run.run_dir, saves_guard.earlier),
                                had_game=lambda: SG.had_game(run.run_dir, saves_guard.earlier), may_end=saves_guard.close_to_launches,
                                run_dir=run.run_dir, blind=common.table_unreadable)
                if given_up is not None:   # fail closed: a game may be up, so neither guard writes anything
                    guard.leave("whether a game is running cannot be told")
                    saves_guard.leave()
    except (Stop, SG.SavesError, L.RunError) as exc:   # nothing was started (the manager refused, or the ini lacks a key)
        stopped = exc
    finally:
        sig.restore()   # after both guards: a second signal must not cut the restore short
    code = stop(stopped, stopped.code) if stopped is not None else 0
    if given_up is not None:
        return stop(Stop(f"gave up waiting: {given_up}. Whether the game is running cannot be told, so neither the ini nor the Saves folder "
                         f"was restored. When the process table can be read again, recover {recovery.launch_steps(run.run_dir)}"),
                    EXIT_INI_NOT_RESTORED)
    if guard is not None and guard.failed:   # what could not be put back is the exit code, whatever stopped the launch
        return stop(Stop(f"the ini was NOT restored; the backup of the owner's ini is {guard.backup}. Nothing was recovered or moved by this "
                         "tool; see the WARNING above and put the ini back by hand"), EXIT_INI_NOT_RESTORED)
    if guard is not None:
        note("ini restored")
    if stopped is not None:   # its own code tells of a game that is still up, and of changed files left beside a game that is not the run's
        lost = not saves_guard.left_open and not common.game_running()
    else:                     # with no game seen the launch's own code says it
        lost = signalled_early or pid is not None or not saves_guard.left_open
    if saves_guard.failed and lost:
        return stop(Stop(f"the Saves folder was NOT fully restored; see above and run `{SG.recovery_cmd(run.run_dir)}`"), EXIT_IO)
    if stopped is not None:
        return code
    if signalled_early:
        return 0
    unclean = False
    if pid is not None:
        verdict, why = loader_logs.session_end(run.target.game_dir, started_at)
        note(f"session end: {verdict}: {why}")
        if verdict == "unclean":
            unclean = True
            print(f"launch_hold.py: game ended without a clean exit ({why}); exit {EXIT_UNCLEAN}", file=sys.stderr)
    if load is not None:
        try:
            same = load.copy.is_file() and saves.sha256_file(load.copy) == load.sha
        except OSError:
            same = False
        note(f"save copy {load.copy}: " + ("unchanged (sha256 verified); left in place" if same else
                                          "CHANGED during the launch (the game must only read it)"))
        if not same:
            return EXIT_REFUSED
    if unclean:
        return EXIT_UNCLEAN
    return 0 if pid is not None else EXIT_LAUNCH


if __name__ == "__main__":
    raise SystemExit(main())

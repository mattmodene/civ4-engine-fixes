"""``civ4-test spike pak-maps`` and ``pak-log``: which pak archives the run's game holds mapped, and when the views appear.

The design, with what every output field means and what the observations decide, is ``docs/pak-mapping-trace-tooling-design.md``
sections 2.1 and 2.2. Standard library only.

``pak-maps`` is read only towards the game: ``/proc`` files and two ini files are read, nothing is sent to the game, nothing is
signalled and no tracer is set. It writes only under ``<run dir>/pak-maps/``, and never over a file. ``--watch`` takes none of the
harness's locks and installs no signal handler.

``pak-log`` is offline: it reads a compatibility-layer debug log, a snapshot and the ini's folder, and writes one JSON file outside
every git work tree. It never looks at the game. The line forms it reads are those of the format probe (``tests/pak-probe/``).

Usage:  civ4-test spike pak-maps --run-dir D --label L
        civ4-test spike pak-maps --run-dir D --label L --watch [--appear-timeout 900]
        civ4-test spike pak-log --log FILE --maps LABEL.json --ini-path PATH --out FILE

Exit codes of pak-maps: 0 written, 2 usage, 4 refused (one line ``pak-maps: <word>: <reason>``), 5 read or write failure.
Exit codes of pak-log: 0 complete, 1 ``incomplete`` (the JSON is written), 2 usage, 5 file error.
"""

from __future__ import annotations

import argparse
import dataclasses
import fcntl
import hashlib
import json
import os
import pathlib
import re
import sys
import time
from collections.abc import Callable

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder

import common  # noqa: E402
import config  # noqa: E402
import launch_hold  # noqa: E402
import manager as mgr  # noqa: E402
import own_game  # noqa: E402
import profile_run  # noqa: E402
import row_census  # noqa: E402
import run_lock  # noqa: E402
import run_record  # noqa: E402

EXIT_OK, EXIT_USAGE, EXIT_REFUSED, EXIT_IO = 0, 2, 4, common.EXIT_IO

SCHEMA, WATCH_SCHEMA, VERSION = "civ4-pak-maps", "civ4-pak-watch", 1
OUT_DIR = "pak-maps"
WATCH_LOCK = "watch.lock"
SUFFIXES = (".maps.txt", ".json", ".maps.unstable.txt", ".watch.json")
GAME_EXE = common.GAME_PROCESS.casefold() + ".exe"
ARCHIVE_SUFFIX = ".fpk"
DELETED = " (deleted)"
FOUR_GIB = 1 << 32
LARGE_BYTES = 16 * 1024 * 1024
READ_PAIRS = 5
PAIR_PAUSE = 1.0
INI_KEYS = ("disablepakmemorymapping", "autosaveinterval", "hidepythonexceptions", "quickstart")
FLAG_KEY = INI_KEYS[0]

APPEAR_TIMEOUT = 900.0
SCAN_EVERY = 1.0
STARTUP_SECONDS = 120.0     # of the game's process: sampled every FAST_SAMPLE, then every SLOW_SAMPLE
FAST_SAMPLE, SLOW_SAMPLE = 0.2, 2.0
ORDER_MARGIN = 0.1          # a sample shows "after" an ini event only when it was taken this much later
RECORD_WAIT = 60            # seconds, one read a second, for the launch's record to be judged after the game has gone

_LABEL = re.compile(r"[a-z0-9-]+")
_MAPS_LINE = re.compile(r"([0-9a-f]+)-([0-9a-f]+) ([r-][w-][x-][ps]) ([0-9a-f]+) ([0-9a-f]+:[0-9a-f]+) (\d+)(?: +(.*))?")

Clock = Callable[[], float]
Sleep = Callable[[float], None]


class Refusal(Exception):
    """A refusal or failure: the word of the design's tables, the reason, the exit code and, for some, what to do next."""

    def __init__(self, word: str, reason: str, code: int = EXIT_REFUSED, hint: str = "") -> None:
        super().__init__(reason)
        self.word, self.code, self.hint = word, code, hint


class BadMaps(Exception):
    """A ``maps`` text that is not a good read of the game's process."""


# ------------------------------------------------------------------------------------------------ the maps text


@dataclasses.dataclass(frozen=True)
class Mapping:
    start: int
    end: int
    perms: str
    offset: int
    dev: str
    inode: int
    path: str       # "" for an anonymous mapping; without a trailing " (deleted)"
    deleted: bool

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    @property
    def is_archive(self) -> bool:
        return self.name.casefold().endswith(ARCHIVE_SUFFIX)


def parse_maps(data: bytes) -> list[Mapping]:
    """Every line of a good read: not empty, ends in a newline, every line parses and one maps the game's exe."""
    if not data:
        raise BadMaps("maps is empty")
    if not data.endswith(b"\n"):
        raise BadMaps("maps does not end in a newline (truncated)")
    out = []
    for line in data.decode("utf-8", "surrogateescape").split("\n")[:-1]:
        m = _MAPS_LINE.fullmatch(line)
        if m is None:
            raise BadMaps("maps holds a line that cannot be parsed")
        path = m.group(7) or ""
        deleted = path.endswith(DELETED)
        out.append(Mapping(int(m.group(1), 16), int(m.group(2), 16), m.group(3), int(m.group(4), 16), m.group(5), int(m.group(6)),
                           path.removesuffix(DELETED), deleted))
    if not any(x.name.casefold() == GAME_EXE for x in out):
        raise BadMaps(f"maps holds no {GAME_EXE} line, so it is not shown to be the game's")
    return out


def read_maps(pid: int) -> tuple[bytes, list[Mapping]]:
    try:
        data = common.proc_file(pid, "maps").read_bytes()
    except OSError as exc:
        raise BadMaps(f"maps cannot be read ({exc.strerror or exc})") from exc
    return data, parse_maps(data)


def archive_lines(maps: list[Mapping]) -> set[tuple[int, int, int, str, int]]:
    return {(m.start, m.end, m.offset, m.dev, m.inode) for m in maps if m.is_archive}


def _groups(maps: list[Mapping]) -> dict[tuple[str, int], list[Mapping]]:
    """File-backed lines by (device, inode): one file mapped as several segments counts once and keeps its identity when renamed."""
    out: dict[tuple[str, int], list[Mapping]] = {}
    for m in maps:
        if m.inode:
            out.setdefault((m.dev, m.inode), []).append(m)
    return out


def _file_bytes(path: str, inode: int) -> int | None:
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return st.st_size if st.st_ino == inode else None


def archives_of(maps: list[Mapping]) -> list[dict]:
    out = []
    for (dev, inode), lines in _groups(maps).items():
        if not lines[0].is_archive:
            continue
        out.append({"name": lines[0].name, "name_key": lines[0].name.casefold(), "dev": dev, "inode": inode,
                    "segments": [{"start": m.start, "end": m.end, "perms": m.perms, "offset": m.offset} for m in lines],
                    "views": sum(1 for m in lines if m.offset == 0), "bytes": sum(m.end - m.start for m in lines),
                    "deleted": any(m.deleted for m in lines), "file_bytes": _file_bytes(lines[0].path, inode)})
    return sorted(out, key=lambda a: (a["name_key"], a["dev"], a["inode"]))


def other_large(maps: list[Mapping]) -> list[dict]:
    found = [{"name": lines[0].name, "bytes": sum(m.end - m.start for m in lines)}
             for lines in _groups(maps).values() if not lines[0].is_archive and lines[0].path.startswith("/")]
    return sorted((f for f in found if f["bytes"] >= LARGE_BYTES), key=lambda f: (f["name"], f["bytes"]))


def memory_of(maps: list[Mapping], pid: int) -> dict:
    def below(lines: list[Mapping]) -> int:
        return sum(max(0, min(m.end, FOUR_GIB) - m.start) for m in lines)

    sizes: dict[str, str] = {}
    try:
        for line in common.proc_file(pid, "status").read_text(errors="replace").splitlines():
            key, _, value = line.partition(":")
            sizes[key] = value.strip()
    except OSError:
        pass

    def kb(key: str) -> int | None:
        words = sizes.get(key, "").split()
        return int(words[0]) if words and words[0].isdigit() else None

    return {"below_4g_bytes": below(maps), "below_4g_accessible_bytes": below([m for m in maps if not m.perms.startswith("---")]),
            "vm_size_kb": kb("VmSize"), "vm_peak_kb": kb("VmPeak"), "vm_rss_kb": kb("VmRSS")}


# ------------------------------------------------------------------------------------------------ the ini evidence


def _ctime_ns(st: os.stat_result) -> int:
    """A seam: no test can set a file's ctime."""
    return st.st_ctime_ns


def config_values(data: bytes) -> dict[str, str | None]:
    """The ``[CONFIG]`` values of ``INI_KEYS``; section and keys match without regard to case."""
    out: dict[str, str | None] = dict.fromkeys(INI_KEYS)
    section = ""
    for line in data.decode("latin-1").splitlines():
        text = line.strip()
        if text.startswith("[") and text.endswith("]"):
            section = text[1:-1].strip().casefold()
        elif section == "config" and not text.startswith(";"):
            key, sep, value = text.partition("=")
            if sep and key.strip().casefold() in out:
                out[key.strip().casefold()] = value.strip()
    return out


def ini_record(path: pathlib.Path) -> dict:
    """One read of ``path``, its ``stat`` taken from the same open file. An absent file is a recorded state."""
    try:
        with open(path, "rb") as fh:
            st = os.fstat(fh.fileno())
            data = fh.read()
    except FileNotFoundError:
        return {"present": False, "dev": None, "inode": None, "mtime_ns": None, "ctime_ns": None, "sha256": None,
                "config": dict.fromkeys(INI_KEYS)}
    return {"present": True, "dev": st.st_dev, "inode": st.st_ino, "mtime_ns": st.st_mtime_ns, "ctime_ns": _ctime_ns(st),
            "sha256": hashlib.sha256(data).hexdigest(), "config": config_values(data)}


def has_guard_edits(rec: dict) -> bool:
    return rec["present"] and rec["config"]["autosaveinterval"] == "0" and rec["config"]["hidepythonexceptions"] == "1"


def bak_is_launch(bak: dict, launched_epoch: float) -> bool:
    """The ``.bak`` looks like the file this launch started with. ``ctime``, not ``mtime``: a renamed file keeps the time of the
    guard's edit, which is before the launch."""
    return has_guard_edits(bak) and bak["ctime_ns"] >= int(launched_epoch * 1e9)


def bak_path(ini: pathlib.Path) -> pathlib.Path:
    return ini.with_name(ini.name + ".bak")


# ------------------------------------------------------------------------------------------------ shared steps


def _load_run(run_dir: pathlib.Path) -> profile_run.Run:
    try:
        run = profile_run.Run.load(run_dir)
        profile_run.check_lock_is_ours(run)
    except profile_run.RunError as exc:
        raise Refusal("not-our-run", str(exc)) from exc
    return run


def _refuse_existing(out: pathlib.Path, label: str) -> None:
    for suffix in SUFFIXES:
        if os.path.lexists(out / (label + suffix)):
            raise Refusal("exists", f"{out / (label + suffix)} exists; a file is never overwritten (take a new label)")


def _find_ini(run: profile_run.Run) -> pathlib.Path:
    try:
        client = profile_run.run_manager(run, None)
        return launch_hold.ini_path(profile_run.status_of(client, run.target))
    except (profile_run.RunError, launch_hold.Stop, common.HarnessError) as exc:
        raise Refusal("manager", str(exc), exc.code) from exc
    except (mgr.ContractError, mgr.ManagerError, config.ConfigError) as exc:
        raise Refusal("manager", str(exc), getattr(exc, "code", EXIT_REFUSED)) from exc


def _publish(path: pathlib.Path, data: bytes) -> None:
    """Whole or not at all, and never over another file (``row_census.publish_new``)."""
    try:
        row_census.publish_new(path, data, "pak-maps file")
    except row_census.CensusError as exc:
        if os.path.lexists(path):
            raise Refusal("exists", str(exc)) from exc
        raise Refusal("write-failed", str(exc), EXIT_IO) from exc


def _json_bytes(doc: dict) -> bytes:
    return (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _word(value: bool | None) -> str:
    return "null" if value is None else "yes" if value else "no"


# ------------------------------------------------------------------------------------------------ the snapshot


def _own_record(run_dir: pathlib.Path) -> dict:
    """The record of the run's game, which must be the one game up; a refusal for anything else."""
    state = common.game_state()
    if state.state == common.STATE_ABSENT:
        raise Refusal("no-game", "no game is running")
    if state.state == common.STATE_LINGERING:   # before `standing`, which reads it as no game
        raise Refusal("lingering", state.message)
    found = own_game.standing(run_dir)
    if found.word == own_game.NO_GAME:
        raise Refusal("no-game", found.why)
    if found.word == own_game.WAITING:
        raise Refusal("launch-not-finished", found.why)
    if found.word != own_game.OWN:
        raise Refusal("not-own-game", found.why, hint=own_game.next_steps(run_dir))
    return found.record


def _same_game(run_dir: pathlib.Path, record: dict) -> None:
    found = own_game.standing(run_dir)
    if found.word != own_game.OWN or (found.record["pid"], found.record["pid_start"]) != (record["pid"], record["pid_start"]):
        raise Refusal("game-changed", f"the game of pid {record['pid']} ended or changed while maps was read"
                      + (f" ({found.why})" if found.why else ""))


def _stable_maps(run_dir: pathlib.Path, record: dict, out: pathlib.Path, label: str, sleep: Sleep) -> tuple[bytes, list[Mapping]]:
    """Two reads that agree on the archive lines; up to ``READ_PAIRS`` pairs."""
    for pair in range(READ_PAIRS):
        if pair:
            sleep(PAIR_PAUSE)
        try:
            _, first = read_maps(record["pid"])
            data, second = read_maps(record["pid"])
        except BadMaps as exc:
            problem = exc
        else:
            if archive_lines(first) == archive_lines(second):
                _same_game(run_dir, record)
                return data, second
            problem = None
        _same_game(run_dir, record)
    if problem is not None:
        raise Refusal("read-failed", str(problem), EXIT_IO)
    _publish(out / f"{label}.maps.unstable.txt", data)
    raise Refusal("unstable", f"the archive lines still differ after {READ_PAIRS} pairs of reads (the last read is kept)", EXIT_IO)


def snapshot(run_dir: pathlib.Path, label: str, clock: Clock, sleep: Sleep) -> int:
    run = _load_run(run_dir)
    out = run_dir / OUT_DIR
    _refuse_existing(out, label)
    record = _own_record(run_dir)
    ini = _find_ini(run)
    data, maps = _stable_maps(run_dir, record, out, label, sleep)
    memory = memory_of(maps, record["pid"])
    ini_now, bak_now = ini_record(ini), ini_record(bak_path(ini))
    _same_game(run_dir, record)
    archives = archives_of(maps)
    doc = {"schema": SCHEMA, "version": VERSION, "label": label, "run_id": run.run_id, "pid": record["pid"],
           "pid_start": record["pid_start"], "launched_epoch": record["launched_epoch"], "taken_epoch": clock(), "archives": archives,
           "other_large": other_large(maps), "memory": memory, "ini": ini_now, "ini_bak": bak_now}
    _publish(out / f"{label}.maps.txt", data)
    _publish(out / f"{label}.json", _json_bytes(doc))   # last: a label with a .json is complete
    names = ",".join(f"{a['name']}:{a['bytes']}" for a in archives)
    print(f"pak-maps: label={label} archives={len(archives)} bytes={sum(a['bytes'] for a in archives)} "
          f"below4g={memory['below_4g_accessible_bytes']} ini_flag={ini_now['config'][FLAG_KEY] or 'null'} "
          f"bak_flag={bak_now['config'][FLAG_KEY] or 'null'} bak_is_launch={_word(bak_is_launch(bak_now, record['launched_epoch']))} "
          f"names={names}")
    return EXIT_OK


# ------------------------------------------------------------------------------------------------ the watch


class IniWatch:
    """``stat`` of the ini and the ``.bak`` at each sample; content is read only when the inode, mtime or ctime changed, and only
    changes are kept. The state at the watch's start is what the first change is told against."""

    def __init__(self, ini: pathlib.Path) -> None:
        self.paths = {"ini": ini, "bak": bak_path(ini)}
        self._keys = {which: self._key(path) for which, path in self.paths.items()}
        self.now = {which: ini_record(path) for which, path in self.paths.items()}
        self.changes: list[dict] = []
        self.at_start: dict | None = None
        self._first = True
        self._bak_is_start = False
        self._bak_changed_other = False
        self.renamed_epoch: float | None = None
        self.written_epoch: float | None = None

    @staticmethod
    def _key(path: pathlib.Path) -> tuple[int, int, int, int] | None:
        try:
            st = os.stat(path)
        except FileNotFoundError:
            return None
        return st.st_dev, st.st_ino, st.st_mtime_ns, _ctime_ns(st)

    def sample(self, seen: float) -> None:
        """One sample of the game."""
        changed = set()
        for which, path in self.paths.items():
            try:
                key = self._key(path)
                if key == self._keys[which]:
                    continue
                rec = ini_record(path)
            except OSError:
                continue        # unreadable for now: looked at again at the next sample
            self._keys[which] = key
            if rec != self.now[which]:
                self.now[which] = rec
                self.changes.append({"seen": seen, "file": which, **rec})
                changed.add(which)
        ini, bak = self.now["ini"], self.now["bak"]
        if self._first:
            self._first = False
            self.at_start = ini if has_guard_edits(ini) else None
        start = self.at_start
        if start is None:
            return
        if bak["present"]:
            if (bak["dev"], bak["inode"]) == (start["dev"], start["inode"]):
                if not self._bak_is_start:
                    self._bak_is_start = True
                    self.renamed_epoch = bak["ctime_ns"] / 1e9
            elif "bak" in changed:
                self._bak_changed_other = True
        version = ("dev", "inode", "mtime_ns", "sha256")
        if (self.written_epoch is None and ini["present"] and ini["config"][FLAG_KEY] is not None
                and any(ini[k] != start[k] for k in version)):
            self.written_epoch = ini["mtime_ns"] / 1e9

    @property
    def bak_inode_is_start(self) -> bool | None:
        if self._bak_is_start:
            return True
        return False if self._bak_changed_other else None


@dataclasses.dataclass
class Samples:
    """The ``maps`` samples of one game."""

    pid: int
    pid_start: str
    process_start: float
    total: int = 0
    skipped: int = 0
    first_delay: float | None = None
    last_good: float | None = None
    gap_startup: float = 0.0
    gap_later: float = 0.0
    archives: dict[tuple[str, int], dict] = dataclasses.field(default_factory=dict)

    def startup(self, when: float) -> bool:
        return when < self.process_start + STARTUP_SECONDS

    def add(self, when: float, maps: list[Mapping]) -> None:
        if self.last_good is None:
            self.first_delay = when - self.process_start
        elif self.startup(self.last_good):
            self.gap_startup = max(self.gap_startup, when - self.last_good)
        else:
            self.gap_later = max(self.gap_later, when - self.last_good)
        for m in maps:
            if m.is_archive and m.inode:
                seen = self.archives.setdefault((m.dev, m.inode), {"name": m.name, "name_key": m.name.casefold(), "dev": m.dev,
                                                                  "inode": m.inode, "last_absent": self.last_good, "first_seen": when})
                seen["last_seen"] = when
        self.total += 1
        self.last_good = when


def order_of(event: dict, renamed: float | None, written: float | None) -> str:
    """Where an archive's first view stands against the ini events. ``last_absent`` is the last good sample that did not yet hold it."""
    absent = event["last_absent"]
    if absent is not None and written is not None and absent >= written + ORDER_MARGIN:
        return "after-write"
    if absent is not None and renamed is not None and absent >= renamed + ORDER_MARGIN:
        return "between"
    return "before-rename"


def _launch_ended_without_game(run_dir: pathlib.Path, since: float) -> bool:
    return any(e.get("state") in ("failed", "refused") and e.get("since", 0) >= since for e in run_record.launches(run_dir))


def _gone(games: list[tuple[int, str | None]] | None, samples: Samples) -> bool:
    """A readable scan that does not list the game, or its ``stat`` is absent or another's. An unreadable table says nothing."""
    if games is not None:
        return (samples.pid, samples.pid_start) not in games
    if run_lock.pid_start(samples.pid) == samples.pid_start:
        return False
    return common.table_unreadable() is None


def _follow(run_dir: pathlib.Path, started: float, appear_timeout: float, ini: IniWatch, clock: Clock,
            sleep: Sleep) -> tuple[Samples, dict[str, int]]:
    """Wait for the game and sample it until it has gone."""
    samples: Samples | None = None
    counts = {"scans_unreadable": 0, "double_sightings": 0}
    doubles = 0
    next_scan = next_sample = started
    while True:
        now = clock()
        if now >= next_scan:
            next_scan = now + SCAN_EVERY
            games = common.games_up()
            readable = not any(pid == 0 for pid, _start in games)
            if not readable:
                counts["scans_unreadable"] += 1
            elif len(games) > 1:
                doubles += 1
                if doubles >= 2:
                    raise Refusal("not-own-game", "two scans in a row showed more than one game; nothing is kept",
                                  hint=own_game.next_steps(run_dir))
                counts["double_sightings"] += 1
            else:
                doubles = 0
            if samples is None:
                ours = []
                for pid, start in games if readable else []:
                    began = run_lock.pid_start_epoch(pid)
                    if began is not None and began >= started:
                        ours.append((pid, start, began))
                if len(ours) == 1:
                    samples = Samples(*ours[0])
                    next_sample = now
                elif _launch_ended_without_game(run_dir, started):
                    raise Refusal("no-game", "the launch of this run failed or was refused")
                elif now >= started + appear_timeout:
                    raise Refusal("no-game", f"no game appeared within {appear_timeout:g} s")
            elif readable and _gone(games, samples):
                return samples, counts
        if samples is not None and clock() >= next_sample:
            when = clock()
            next_sample = when + (FAST_SAMPLE if samples.startup(when) else SLOW_SAMPLE)
            try:
                _, maps = read_maps(samples.pid)
            except BadMaps:
                maps = None
            if _gone(None, samples):    # after the read: what was read must be this process's
                return samples, counts
            if run_lock.pid_start(samples.pid) != samples.pid_start:
                samples.skipped += 1    # the table cannot be read: whose maps this was is not known
            else:
                ini.sample(when)
                if maps is None:
                    samples.skipped += 1
                else:
                    samples.add(when, maps)
        due = next_scan if samples is None else min(next_scan, next_sample)
        sleep(max(0.0, due - clock()))


def _proven(run: profile_run.Run, samples: Samples, sleep: Sleep) -> None:
    """The sampled game must be the run's own by its record; nothing is kept of any other."""
    try:
        profile_run.check_lock_is_ours(run)
    except profile_run.RunError as exc:
        raise Refusal("not-our-run", str(exc)) from exc
    for attempt in range(RECORD_WAIT + 1):
        if attempt:
            sleep(SCAN_EVERY)
        try:
            record = run_record.read_game(run.run_dir)
        except run_record.RunRecordError as exc:
            raise Refusal("not-own-game", str(exc), hint=own_game.next_steps(run.run_dir)) from exc
        if record is not None:
            if (record["pid"], record["pid_start"]) == (samples.pid, samples.pid_start):
                return
            raise Refusal("not-own-game", f"the sampled game (pid {samples.pid}) is not the one the run recorded (pid {record['pid']})",
                          hint=own_game.next_steps(run.run_dir))
    raise Refusal("not-own-game", f"no proven record of the sampled game (pid {samples.pid}) within {RECORD_WAIT} s",
                  hint=own_game.next_steps(run.run_dir))


def watch(run_dir: pathlib.Path, label: str, appear_timeout: float, clock: Clock, sleep: Sleep) -> int:
    run = _load_run(run_dir)
    out = run_dir / OUT_DIR
    _refuse_existing(out, label)
    out.mkdir(exist_ok=True)
    with open(out / WATCH_LOCK, "a+b") as lock:     # held while this watch lives: a second one would take a later launch's game
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refusal("watch-running", "another watch of this run is still running") from None
        state = common.game_state()
        if state.state != common.STATE_ABSENT:
            raise Refusal("game-already-up", state.message if state.state == common.STATE_LINGERING else state.note)
        ini = IniWatch(_find_ini(run))
        started = clock()
        print(f"pak-maps: watching label={label}", flush=True)
        samples, counts = _follow(run_dir, started, appear_timeout, ini, clock, sleep)
        if not samples.total:
            raise Refusal("no-sample", "the game ended before the first maps sample")
        _proven(run, samples, sleep)
        events = sorted(samples.archives.values(), key=lambda a: (a["name_key"], a["dev"], a["inode"]))
        order = [{"name": e["name"], "dev": e["dev"], "inode": e["inode"],
                  "order": order_of(e, ini.renamed_epoch, ini.written_epoch)} for e in events]
        doc = {"schema": WATCH_SCHEMA, "version": VERSION, "pid": samples.pid, "pid_start": samples.pid_start,
               "process_start_epoch": samples.process_start, "samples_total": samples.total,
               "first_sample_delay": samples.first_delay, "longest_gap_startup": samples.gap_startup,
               "longest_gap_later": samples.gap_later, "samples_skipped": samples.skipped, **counts, "ini_at_start": ini.at_start,
               "ini_changes": ini.changes, "archive_events": events, "ini_renamed_epoch": ini.renamed_epoch,
               "ini_written_epoch": ini.written_epoch, "bak_inode_is_start": ini.bak_inode_is_start, "order": order}
        _publish(out / f"{label}.watch.json", _json_bytes(doc))
    words = ",".join(f"{o['name']}:{o['order']}" for o in order)
    print(f"pak-maps: watch label={label} samples={samples.total} archives={len(events)} "
          f"bak_inode_is_start={_word(ini.bak_inode_is_start)} order={words}")
    return EXIT_OK


# ------------------------------------------------------------------------------------------------ pak-log: the line forms

LOG_SCHEMA = "civ4-pak-log"
EXIT_INCOMPLETE = 1
HEADER = "Effective WINEDEBUG:"
CHANNELS = frozenset(("+timestamp", "+pid", "+tid", "+loaddll", "+file", "+virtual", "+server"))   # the probe: A4, A7 need +server
UNTIED_BYTES = LARGE_BYTES
RELEVANT_MAX = 200
ANONYMOUS = ""      # the tie of a section with no file behind it
RELEVANT = (".fpk", "civilizationiv", "civili~", "civi~", "ntmapviewofsection", "virtual_map_section", "map_view", "unmap_view",
            "create_mapping", "ntcreatesection", "ntunmapviewofsection", "mapviewoffile", "createfilemapping", "unmapviewoffile")

# <timestamp>:<pid>:<tid>:<class>:<channel>:<function> <arguments>
_CLIENT = re.compile(r"\d+\.\d+:([0-9a-f]{4}):([0-9a-f]{4}):(?:trace|warn|fixme|err):(\w+):(\w+) ?(.*)")
# a wineserver line (+server): <tid>: <request>( ... ) and <tid>: <request>() = <status> { ... }
_SERVER = re.compile(r"([0-9a-f]{4}): (\*?\w+\*?)(.*)")
# a second line's start inside a line: two writers' pieces run together
_GLUED = re.compile(r"\d+\.\d+:[0-9a-f]{4}:[0-9a-f]{4}:(?=trace:|warn:|fixme:|err:)|[0-9a-f]{4}: \*?\w+\*?(?=\( |\(\) = )")
_CREATE = re.compile(r'handle=\S+ (access=\S+) name=L"((?:[^"\\]|\\.)*)" objattr=\S+ root=(\S+) .*?(sharing=\S+ disp=\S+ options=\S+)')
_LOADED_EXE = re.compile(r'Loaded L"(?:[^"\\]|\\.)*\\\\' + GAME_EXE.replace(".", r"\.") + r'"', re.IGNORECASE)
_MAP_SECTION = re.compile(r"handle=0x([0-9a-f]+) size=[0-9a-f]+ offset=[0-9a-f]+")
_DUMP_VIEW = re.compile(r"View: 0x([0-9a-f]+) - 0x([0-9a-f]+) \S+ \(file\)")
_READ = re.compile(r"\(0x([0-9a-f]+),|([0-9a-f]{8}) ")
_RETURNING = re.compile(r"returning ([0-9A-F]{8}(?:[0-9A-F]{8})?)")
_MAP_STATUS = re.compile(r"status ([0-9a-f]+)\.")
_NOT_FOUND = re.compile(r'L"((?:[^"\\]|\\.)*)" not found \([0-9a-f]{8}\)')
_NAME = re.compile(r'name=L"((?:[^"\\]|\\.)*)"')
_ANY_VIEW = re.compile(r"View: 0x[0-9a-f]+ - 0x[0-9a-f]+ \S+ \([a-z]+\)")
_RANGE = re.compile(r" *0x[0-9a-f]+ - 0x[0-9a-f]+ \S+")
# server lines: a whole request, and a whole reply (with the handle, for the two requests that return one)
_REQUEST = re.compile(r"\( .* \)")
_REPLY = re.compile(r"\(\) = (0|[A-Z][A-Z0-9_]*|[0-9a-f]+)(?![\w])")
_HANDLE_REPLY = re.compile(r"\(\) = (0|[A-Z][A-Z0-9_]*|[0-9a-f]+) \{ handle=([0-9a-f]{4,}) \}")
_HIDING_REQUESTS = ("create_file", "create_mapping", "map_view", "unmap_view")   # a lost one may hide an open, a view or an unmap
_SERVER_RULES = frozenset(("init_first_thread", "create_file", "create_mapping", "unmap_view", "close_handle"))
_HANDLE = re.compile(r"\bhandle=([0-9a-f]+)")
_PID = re.compile(r"\bpid=([0-9a-f]+), tid=([0-9a-f]+)")
_FILE_HANDLE = re.compile(r"\bfile_handle=([0-9a-f]+)")
_BASE = re.compile(r"\bbase=([0-9a-f]+)")
_ESCAPE = re.compile(r'\\(?:([\\"nrt])|([0-9a-f]{4}))')
_SHORT_INI = re.compile(r"civili~\d+\.ini|civi~[a-z0-9]{3}\.ini")    # an 8.3 name as Windows forms it, and as Wine does
# Client traces that name a file or a mapping and are no event of their own: the open is read from NtCreateFile, the view from
# virtual_map_section and dump_view.
_KNOWN = frozenset((
    ("file", "CreateFileW"), ("file", "RtlDosPathNameToNtPathName_U_WithStatus"), ("file", "RtlGetFullPathName_U"),
    ("file", "RtlGetFullPathName_UEx"), ("file", "get_nt_and_unix_names"), ("file", "NtQueryDirectoryFile"),
    ("file", "read_directory_data_stat"), ("file", "append_entry"), ("file", "init_cached_dir_data"), ("file", "FindFirstFileExW"),
    ("file", "FindNextFileW"), ("file", "GetShortPathNameA"), ("file", "GetShortPathNameW"), ("file", "GetLongPathNameW"),
    ("file", "GetFileAttributesW"), ("virtual", "NtMapViewOfSection")))


def unescape(text: str) -> str:
    """Wine's escaped string back to what it names."""
    return _ESCAPE.sub(lambda m: {"n": "\n", "r": "\r", "t": "\t"}.get(m[1], m[1]) if m[1] else chr(int(m[2], 16)), text)


def windows_name(path: str) -> str:
    return path.replace("/", "\\").rsplit("\\", 1)[-1]


def is_ini_name(path: str) -> bool:
    name = windows_name(path).casefold()
    return name == profile_run.INI_NAME.casefold() or _SHORT_INI.fullmatch(name) is not None


def is_archive_path(path: str | None) -> bool:
    return bool(path) and windows_name(path).casefold().endswith(ARCHIVE_SUFFIX)


@dataclasses.dataclass
class Open:
    line: int
    pid: int
    tid: int
    path: str
    relative: bool
    args: str
    handle: int | None = None
    failed: bool = False
    first_read: int | None = None


@dataclasses.dataclass
class View:
    line: int
    pid: int
    base: int
    size: int
    tie: str | None     # the file's path, ANONYMOUS, or None when the lines do not tell
    map_args: str | None
    section_args: str | None
    unmap_line: int | None = None


class LogReader:
    """One pass over the log. It keeps only the events that name the ini or an archive, the views that may be an archive's (a base of
    the snapshot, a tied archive, or large and tied to no file) and one handle table per process, so its memory does not grow with the
    log's length."""

    def __init__(self, bases: set[int]) -> None:
        self.bases = bases
        self.lines = self.unparsed = 0
        self.relevant: list[dict] = []
        self.first_relevant: int | None = None
        self.header: str | None = None
        self.exe_pid: int | None = None
        self.events = dict.fromkeys(("open", "section", "view", "unmap", "close"), 0)
        self.opens: list[Open] = []          # of an ini or an archive
        self.views: list[View] = []
        self.sections: list[dict] = []       # on an archive: did a view follow
        self._pids: dict[int, int] = {}      # tid -> pid
        self._handles: dict[tuple[int, int], tuple[str, object]] = {}
        self._open: dict[int, Open] = {}     # by tid: an entry line waiting for its result
        self._request: dict[int, tuple[str, str]] = {}     # by tid: a server request waiting for its reply
        self._map_args: dict[int, str] = {}
        self._mapping: dict[int, dict] = {}                # by tid: virtual_map_section until its status
        self._latest: dict[tuple[int, int], View] = {}     # (pid, base) -> the last kept view
        self.replies = 0     # server reply lines: without one, +server did not reach the log

    def feed(self, line: str) -> None:
        self.lines += 1
        line = line.rstrip("\r\n")
        if self.header is None and line.startswith(HEADER):
            self.header = line
            return
        starts = [m.start() for m in _GLUED.finditer(line) if m.start()]
        if not starts:
            self._line(line)
            return
        # The first piece was cut off by another writer: it is counted and not read. Each later piece starts a whole line's prefix.
        self._damaged(line[:starts[0]], self._could_hide(line[:starts[0]]))
        for begin, end in zip(starts, [*starts[1:], len(line)]):
            self._line(line[begin:end])

    def _line(self, line: str) -> None:
        m = _CLIENT.fullmatch(line)
        if m is not None:
            pid, tid = int(m[1], 16), int(m[2], 16)
            self._pids[tid] = pid
            cls = line.split(":", 4)[3]
            if not self._client(line, pid, tid, cls, m[3], m[4], m[5]):
                self._note_relevant(line)
            return
        m = _SERVER.fullmatch(line)
        if m is not None:
            self._server(line, int(m[1], 16), m[2], m[3])
            return
        self.unparsed += 1
        self._note_relevant(line)

    def _damaged(self, text: str, hides: bool) -> None:
        """A torn line: counted, and kept as relevant when it could hide an ini open, an archive open or a view."""
        self.unparsed += 1
        self._note_relevant(text, hides)

    @staticmethod
    def _could_hide(text: str) -> bool:
        """Whether a cut piece of a line may have been an open of the ini or an archive, or part of a view."""
        m = _CLIENT.fullmatch(text)
        if m is None:
            server = _SERVER.fullmatch(text)
            if server is None:
                return True
            if not server[3]:     # nothing follows the name: it may itself be cut
                return any(request.startswith(server[2]) for request in _HIDING_REQUESTS)
            return server[2] in _HIDING_REQUESTS
        function, args = m[4], m[5]
        if function == "NtCreateFile":
            name = _NAME.search(args)
            return name is None or is_ini_name(unescape(name[1])) or is_archive_path(unescape(name[1]))
        if m[3] == "virtual":
            return function in ("virtual_map_section", "dump_view") or not args
        return not args

    def _note_relevant(self, line: str, hides: bool = False) -> None:
        low = line.casefold()
        if hides or any(word in low for word in RELEVANT):
            if self.first_relevant is None:
                self.first_relevant = self.lines
            if len(self.relevant) < RELEVANT_MAX:
                self.relevant.append({"line": self.lines, "text": line})

    def _client(self, line: str, pid: int, tid: int, cls: str, channel: str, function: str, args: str) -> bool:
        """False when no rule knows the line."""
        key = (channel, function)
        if not args:     # every trace of these channels has arguments: the line was cut
            self._damaged(line, self._could_hide(line))
            return True
        if key == ("file", "NtCreateFile"):
            if cls == "warn":
                return self._not_found(tid, args)
            return self._nt_create(line, pid, tid, args)
        if key == ("file", "CreateFileW") and cls == "trace" and not args.startswith('L"'):
            r = _RETURNING.fullmatch(args)
            if r is None:
                self._damaged(line, False)
                return True
            entry = self._open.pop(tid, None)
            if entry is not None:
                if int(r[1], 16) in (0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
                    entry.failed = True
                else:
                    self._opened(entry, int(r[1], 16))
            return True
        if key in (("file", "NtReadFile"), ("file", "ReadFile")):
            r = _READ.match(args)
            if r is not None:
                kind, what = self._handles.get((pid, int(r[1] or r[2], 16)), (None, None))
                if kind == "file" and what.first_read is None:
                    what.first_read = self.lines
            return True
        if key == ("loaddll", "build_module"):
            if self.exe_pid is None and _LOADED_EXE.match(args):
                self.exe_pid = pid
            return True
        if channel == "virtual":
            return self._virtual(line, pid, tid, function, args)
        return key in _KNOWN

    def _not_found(self, tid: int, args: str) -> bool:
        """``warn`` ``L"..." not found (status)``: the open of this thread that names the same file failed, and is no event."""
        m = _NOT_FOUND.fullmatch(args)
        if m is None:
            return False
        entry = self._open.get(tid)
        if entry is not None and entry.path == unescape(m[1]):
            del self._open[tid]
            entry.failed = True
            self.events["open"] -= 1
        return True

    def _nt_create(self, line: str, pid: int, tid: int, args: str) -> bool:
        m = _CREATE.match(args)
        if m is None:
            self._damaged(line, self._could_hide(line))
            return True
        path = unescape(m[2])
        opened = Open(self.lines, pid, tid, path, m[3] != "(nil)", f"{m[1]} {m[4]}")
        self._open[tid] = opened
        self.events["open"] += 1
        if is_ini_name(path) or is_archive_path(path):
            self.opens.append(opened)
        return True

    def _opened(self, entry: Open, handle: int) -> None:
        entry.handle = handle
        self._handles[(entry.pid, handle)] = ("file", entry)

    def _virtual(self, line: str, pid: int, tid: int, function: str, args: str) -> bool:
        if function == "NtMapViewOfSection":
            self._map_args[tid] = args
        elif function == "virtual_map_section":
            m, status = _MAP_SECTION.fullmatch(args), _MAP_STATUS.fullmatch(args)
            if m is not None:
                kind, what = self._handles.get((pid, int(m[1], 16)), (None, None))
                section = what if kind == "section" else None
                self._mapping[tid] = {"section": section, "view": None, "map_args": self._map_args.pop(tid, None)}
            elif status is not None:
                pending = self._mapping.pop(tid, None)
                if pending is not None and pending["view"] is not None and int(status[1], 16) == 0:
                    self._viewed(pid, pending)
            else:
                self._damaged(line, True)
        elif function == "dump_view":
            pending = self._mapping.get(tid)
            m = _DUMP_VIEW.fullmatch(args)
            if m is not None:
                if pending is not None and pending["view"] is None:
                    base = int(m[1], 16)
                    pending["view"] = (self.lines, base, int(m[2], 16) - base + 1)
            elif not (_ANY_VIEW.fullmatch(args) or _RANGE.fullmatch(args)):
                self._damaged(line, True)
        else:
            return ("virtual", function) in _KNOWN
        return True

    def _viewed(self, pid: int, pending: dict) -> None:
        line, base, size = pending["view"]
        section = pending["section"]
        tie = None if section is None else section["tie"]
        self.events["view"] += 1
        if section is not None:
            section["viewed"] = True
        if base in self.bases or is_archive_path(tie) or (tie is None and size >= UNTIED_BYTES):
            view = View(line, pid, base, size, tie, pending["map_args"], None if section is None else section["args"])
            self.views.append(view)
            self._latest[(pid, base)] = view
        else:
            self._latest.pop((pid, base), None)

    def _server(self, line: str, tid: int, request: str, rest: str) -> None:
        if not rest:     # cut off inside or right after the request's name
            self._damaged(line, self._could_hide(line))
            return
        wants_handle = request in ("create_file", "create_mapping")
        reply = (_HANDLE_REPLY if wants_handle else _REPLY).match(rest)
        if reply is None:
            if request not in _SERVER_RULES:
                self.replies += rest.startswith("() = ")
            elif _REQUEST.fullmatch(rest):
                if request in ("create_mapping", "unmap_view", "close_handle"):
                    self._request[tid] = (request, rest)
            else:
                self._damaged(line, self._could_hide(line))
            return
        self.replies += 1
        ok = reply[1] == "0"
        if request == "init_first_thread":
            found = _PID.search(rest)
            if found:
                self._pids[int(found[2], 16)] = int(found[1], 16)
            return
        if request == "create_file":
            entry = self._open.pop(tid, None)
            if entry is not None:
                if ok:
                    self._opened(entry, int(reply[2], 16))
                else:
                    entry.failed = True
            return
        asked, args = self._request.pop(tid, ("", ""))
        pid = self._pids.get(tid)
        if asked != request or not ok or pid is None:
            return
        if request == "create_mapping":
            self._section(pid, int(reply[2], 16), args)
        elif request == "unmap_view":
            m = _BASE.search(args)
            if m is not None:
                self.events["unmap"] += 1
                view = self._latest.get((pid, int(m[1], 16)))
                if view is not None and view.unmap_line is None:
                    view.unmap_line = self.lines
        elif request == "close_handle":
            m = _HANDLE.search(args)
            if m is not None:
                self.events["close"] += 1
                self._handles.pop((pid, int(m[1], 16)), None)

    def _section(self, pid: int, handle: int, args: str) -> None:
        m = _FILE_HANDLE.search(args)
        file_handle = int(m[1], 16) if m else 0
        tie: str | None = ANONYMOUS
        if file_handle:
            kind, what = self._handles.get((pid, file_handle), (None, None))
            tie = what.path if kind == "file" else None
        section = {"pid": pid, "line": self.lines, "tie": tie, "args": args.strip("() ").split(", objattr=")[0], "viewed": False}
        self._handles[(pid, handle)] = ("section", section)
        self.events["section"] += 1
        if is_archive_path(tie):
            self.sections.append(section)


# ------------------------------------------------------------------------------------------------ pak-log: which ini, which order


def prefix_of(ini: pathlib.Path) -> pathlib.Path | None:
    """The Wine prefix that holds ``ini``: the nearest folder above it with ``drive_c`` or ``dosdevices``."""
    for path in (ini.absolute(), ini.resolve()):
        for folder in path.parents:
            if (folder / "drive_c").is_dir() or (folder / "dosdevices").is_dir():
                return folder
    return None


def host_path(logged: str, prefix: pathlib.Path) -> pathlib.Path | None:
    """The host file a logged absolute Windows path names inside ``prefix``: components matched without regard to case, links
    followed. None for a relative or unresolvable path."""
    m = re.fullmatch(r"(?:\\\?\?\\|\\\\\?\\)?([A-Za-z]):\\(.*)", logged.replace("/", "\\"))
    if m is None:
        return None
    drive = m[1].lower()
    at = prefix / "dosdevices" / f"{drive}:"
    if not at.is_dir():
        if drive != "c":
            return None
        at = prefix / "drive_c"
    for part in m[2].split("\\"):
        if part in ("", "."):
            continue
        if part == "..":
            at = at.resolve().parent
            continue
        if not os.path.lexists(at / part):
            try:
                same = sorted(n for n in os.listdir(at) if n.casefold() == part.casefold())
            except OSError:
                return None
            if not same:
                return None
            part = same[0]
        at = at / part
    return at if at.exists() else None


def ini_verdict(opened: Open, ini: pathlib.Path, prefix: pathlib.Path) -> str:
    """``edited``, ``other-file`` or ``unresolved`` (a relative, short or unresolvable path)."""
    if opened.relative or windows_name(opened.path).casefold() != profile_run.INI_NAME.casefold():
        return "unresolved"
    found = host_path(opened.path, prefix)
    if found is None:
        return "unresolved"
    return "edited" if os.path.samefile(found, ini) else "other-file"


def snapshot_bases(doc: dict) -> dict[int, str]:
    """Base address of each view in the snapshot -> the archive's name. A segment that only continues the one before it (the next
    address and the next offset) is part of the same view."""
    out: dict[int, str] = {}
    for archive_ in doc["archives"]:
        end = offset = None
        for seg in sorted(archive_["segments"], key=lambda x: x["start"]):
            if (seg["start"], seg["offset"]) != (end, offset):
                out[seg["start"]] = archive_["name"]
            end, offset = seg["end"], seg["offset"] + seg["end"] - seg["start"]
    return out


def judge(reader: LogReader, bases: dict[int, str], ini: pathlib.Path, prefix: pathlib.Path) -> dict:
    """The events read, against the snapshot and the edited ini."""
    game = reader.exe_pid
    if game is None:
        pids = [v.pid for v in reader.views if v.base in bases]
        game = max(set(pids), key=pids.count) if pids else None

    ini_opens, verdicts = [], []
    first_open: Open | None = None
    for o in reader.opens:
        if o.failed or not is_ini_name(o.path):
            continue
        verdict = ini_verdict(o, ini, prefix)
        ini_opens.append({"line": o.line, "pid": o.pid, "tid": o.tid, "path": o.path, "resolved": verdict})
        if o.pid == game:
            verdicts.append(verdict)
            if verdict == "edited" and first_open is None:
                first_open = o
    ini_open = next((w for w in ("edited", "unresolved", "other-file") if w in verdicts), "none")

    mine = [v for v in reader.views if v.pid == game]
    persisting: dict[int, View] = {v.base: v for v in mine if v.base in bases}     # the last view at each base wins
    conflicts = [{"base": base, "line": v.line, "snapshot": bases[base], "handles": v.tie} for base, v in sorted(persisting.items())
                 if v.tie is not None and windows_name(v.tie).casefold() != bases[base].casefold()]

    views, untied = [], 0
    named: dict[str, tuple[str, list[View], list[View]]] = {name.casefold(): (name, [], []) for name in bases.values()}
    for v in mine:
        persists = persisting.get(v.base) is v
        if persists:
            name = bases[v.base]
        elif is_archive_path(v.tie):
            name = windows_name(v.tie)
        elif v.tie is None and v.size >= UNTIED_BYTES:
            name = None
            untied += 1
        else:
            continue
        views.append({"archive": name, "base": v.base, "size": v.size, "view_line": v.line, "unmap_line": v.unmap_line,
                      "persists": persists})
        if name is not None:
            entry = named.setdefault(name.casefold(), (name, [], []))
            entry[1].append(v)
            if persists:
                entry[2].append(v)

    archives, deciding = [], []
    for key, (name, all_views, kept) in sorted(named.items()):
        decide = kept or all_views[-1:]
        deciding.extend(v.line for v in decide)
        opened = next((o for o in reader.opens if o.pid == game and not o.failed and windows_name(o.path).casefold() == key), None)
        first = min(decide, key=lambda v: v.line) if decide else None
        archives.append({"name": name, "first_open_line": opened.line if opened else None,
                         "open_args": opened.args if opened else None, "deciding_view_line": first.line if first else None,
                         "map_args": first.map_args if first else None, "section_args": first.section_args if first else None,
                         "persists": bool(kept)})

    header = set() if reader.header is None else set(reader.header[len(HEADER):].strip().split(","))
    incomplete = []
    if not CHANNELS <= header:
        incomplete.append("no header with the wanted channels")
    elif not reader.replies:
        incomplete.append("no server reply line")
    if ini_open in ("unresolved", "none"):
        incomplete.append(f"ini_open is {ini_open}")
    if set(bases) - set(persisting):
        incomplete.append("a base of the snapshot has no view")
    if conflicts:
        incomplete.append("link_conflict")
    if any(s["pid"] == game and not s["viewed"] for s in reader.sections):
        incomplete.append("a section on an archive has no view")
    if untied:
        incomplete.append("a large view is tied to no file")
    order = None
    if ini_open == "edited":
        if not deciding:
            order = "no-views"
        elif all(line > first_open.line for line in deciding):
            order = "ini-first"
        else:
            order = "maps-first" if all(line < first_open.line for line in deciding) else "mixed"
            first_view = min(v["view_line"] for v in views)
            # An earlier ini open may have been missed. For maps-first any unresolved ini path counts, for mixed one before the views.
            unresolved = any(o["resolved"] == "unresolved" and o["pid"] == game and (order == "maps-first" or o["line"] < first_view)
                             for o in ini_opens)
            if unresolved or (reader.first_relevant is not None and reader.first_relevant < first_view):
                incomplete.append(f"{order} is not shown: an earlier ini open may have been missed")
    return {"header": reader.header, "game_pid": game, "ini_open": ini_open, "ini_opens": ini_opens,
            "ini_first_read": first_open.first_read if first_open else None, "archives": archives, "views": views,
            "views_untied": untied, "link_conflict": conflicts, "order": "incomplete" if incomplete else order, "incomplete": incomplete,
            "lines_total": reader.lines, "events": reader.events, "unparsed": reader.unparsed, "unparsed_relevant": reader.relevant}


def pak_log(log: pathlib.Path, maps: pathlib.Path, ini: pathlib.Path, out: pathlib.Path) -> int:
    repo = config.inside_git_work_tree(out.resolve().parent)
    if repo is not None:
        raise Refusal("refused", f"--out {out} is inside the git work tree {repo}: a log's content is never committed", EXIT_USAGE)
    if os.path.lexists(out):
        raise Refusal("exists", f"{out} exists; a file is never overwritten (name another file)", EXIT_IO)
    try:
        snap = json.loads(maps.read_text(encoding="utf-8"))
        if snap["schema"] != SCHEMA or snap["version"] != VERSION:
            raise ValueError(f"not a version-{VERSION} {SCHEMA} file")
        bases = snapshot_bases(snap)
    except (ValueError, KeyError, TypeError) as exc:
        raise Refusal("file-error", f"--maps {maps} is not a readable snapshot ({exc!r})", EXIT_IO) from exc
    ini.stat()      # the file the run edited must be there
    prefix = prefix_of(ini)
    if prefix is None:
        raise Refusal("file-error", f"--ini-path {ini} lies in no Wine prefix (no drive_c or dosdevices above it)", EXIT_IO)
    reader = LogReader(set(bases))
    with open(log, encoding="utf-8", errors="replace", newline="\n") as fh:
        for line in fh:
            reader.feed(line)
    doc = {"schema": LOG_SCHEMA, "version": VERSION, **judge(reader, bases, ini, prefix)}
    _publish(out, _json_bytes(doc))
    print(f"pak-log: ini_open={doc['ini_open']} order={doc['order'] or 'null'} archives={len(doc['archives'])} "
          f"views={len(doc['views'])} views_untied={doc['views_untied']} unparsed_relevant={len(doc['unparsed_relevant'])}")
    return EXIT_INCOMPLETE if doc["incomplete"] else EXIT_OK


# ------------------------------------------------------------------------------------------------ the command line


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="civ4-test spike", description="the pak mapping trace's two tools")
    sub = p.add_subparsers(dest="command", required=True)
    m = sub.add_parser("pak-maps", help="the pak archives the run's game holds mapped (read only)")
    m.add_argument("--run-dir", required=True, help="the profile run's folder")
    m.add_argument("--label", required=True, help="names the output files ([a-z0-9-]+); a repeat takes a new label")
    m.add_argument("--watch", action="store_true", help="started before launch-hold: sample from the game's start until it has gone")
    m.add_argument("--appear-timeout", type=float, help=f"with --watch: seconds to wait for the game (default {APPEAR_TIMEOUT:g})")
    g = sub.add_parser("pak-log", help="read a compatibility-layer log against a snapshot (offline)")
    g.add_argument("--log", required=True, help="the log (steam-<id>.log)")
    g.add_argument("--maps", required=True, help="the <label>.json that pak-maps took of the same process")
    g.add_argument("--ini-path", required=True, help="the host path of the CivilizationIV.ini the run edited")
    g.add_argument("--out", required=True, help="the JSON to write (never overwritten; outside every git work tree)")
    return p


def main(argv: list[str] | None = None, *, clock: Clock = time.time, sleep: Sleep = time.sleep) -> int:
    """``argv`` starts with the verb: ``pak-maps`` or ``pak-log``."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        if args.command == "pak-maps":
            if not _LABEL.fullmatch(args.label):
                parser.error("--label must match [a-z0-9-]+")
            if args.appear_timeout is not None and not args.watch:
                parser.error("--appear-timeout needs --watch")
    except SystemExit as exc:
        return int(exc.code or 0)
    try:
        if args.command == "pak-log":
            return pak_log(*(pathlib.Path(x) for x in (args.log, args.maps, args.ini_path, args.out)))
        run_dir = pathlib.Path(args.run_dir).resolve()
        if args.watch:
            return watch(run_dir, args.label, APPEAR_TIMEOUT if args.appear_timeout is None else args.appear_timeout, clock, sleep)
        return snapshot(run_dir, args.label, clock, sleep)
    except Refusal as exc:
        print(f"{args.command}: {exc.word}: {exc}", file=sys.stderr)
        if exc.hint:
            print(exc.hint, file=sys.stderr)
        return exc.code
    except OSError as exc:
        print(f"{args.command}: file-error: {exc}", file=sys.stderr)
        return EXIT_IO


if __name__ == "__main__":
    raise SystemExit(main())

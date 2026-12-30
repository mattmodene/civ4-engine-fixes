"""The observed game and the real world around it: what AgentRepl says about the loaded map, the loader log of one launch,
and the `Env` seam every session script is tested through (a test gives it a fake).

What can and cannot be driven (AUT-002, 2026-12-13): inside a running single-player game a named save is loaded with the console call
`CyInterface().exitingToMainMenu(<absolute path>, False)` (``console_load``; bound to Python, observed loading two saves). At the main
menu the same call does nothing, so a game there is entered by `/FXSLOAD` at launch, a relaunch (`guided.lifecycle.quit_and_relaunch`), a
`quickstart` new game (`civ4-test new-game`) or the operator's Load Game; the Python API has no call that starts a game from the menu.
`CyGame.doControl(CONTROL_LOAD_GAME)` only opens the load screen and `CONTROL_QUICK_LOAD` loads the quick-save slot (not a named save).

What the console answers depends on where the game is. AgentRepl's status carries `context: menu|game|worldbuilder` (AUT-001), and with
the automation module installed and enabled the console answers at the main menu and in WorldBuilder too. `RealEnv.look` reads that key
first: at `menu` and `worldbuilder` it sends NOTHING (only a game answers the probe and every other game read), at `game` it sends the
probe, and a status that is stale, missing or has no `context` is `NO_ANSWER`, never "at the main menu".
"""

from __future__ import annotations

import dataclasses
import enum
import os
import pathlib
import re
import subprocess
import time
from typing import Protocol

import own_game
import signal_hold

HARNESS = pathlib.Path(__file__).resolve().parent.parent
DISPATCHER = HARNESS / "civ4-test"

PASS, FAIL, UNREAD, NOTEX = 0, 1, 2, 3   # a check's result: pass, fail, unreadable (a fail), not exercised

LAUNCH_LOG_SLACK_SECONDS = 5.0   # a log stamped up to this long before a launch's recorded start still belongs to that launch


def abs_path(text: str) -> pathlib.Path:
    """argparse `type=` for a folder the script hands on to another command (`profile apply --run-dir`, the stage paths the manager checks):
    absolute from the moment it is parsed, so a relative `--run-dir` cannot reach a callee that wants an absolute path (run 20261216-030154)."""
    return pathlib.Path(os.path.abspath(text))


def capture_name(name: str) -> str:
    """A step's snapshot name as `spike capture --name` takes it (letters, digits, `-`, `_` only: `P4.new` made exit 2 in run 20261216-030154)."""
    return re.sub(r"[^A-Za-z0-9_-]", "-", name)


def in_launch(stamp: float, since: float) -> bool:
    """True when a log stamped `stamp` (epoch) was written by the launch that began at `since`: the one place the slack lives."""
    return stamp >= since - LAUNCH_LOG_SLACK_SECONDS


def default_launch():
    """The launch configuration resolved from the harness's own defaults (the one resolution every caller shared)."""
    import argparse

    import launch as L
    ap = argparse.ArgumentParser()
    L.add_launch_arguments(ap)
    return L.resolve_launch(ap.parse_args([]))


# ------------------------------------------------------------------------------------------------ the observed game

@dataclasses.dataclass(frozen=True)
class Obs:
    w: int
    h: int
    active: int
    turn: int
    units: int
    top: int          # land plots in row h-3 (0 on the stock probe, > 0 on the land-to-the-top variant)
    script: str
    marked: int = -1  # how many of the asked marker plots hold a unit (-1: none were asked)


class Sight(enum.Enum):
    """What one console request told. The three answers are different facts and no caller may treat two of them alike:
    NO_ANSWER (the request failed or timed out, or the status is stale or has no context: the console is off, not up yet, or the
    engine is busy; nothing is known about the game, and it never means "at the main menu"), NO_MAP (the probe answered and no map
    is loaded: a load screen), MENU and WORLDBUILDER (the status says `context: menu` or `worldbuilder`: the console answers there
    with the automation module, and no game request was sent) and MAP (a map is loaded)."""

    NO_ANSWER = "no-answer"
    NO_MAP = "no-map"
    MAP = "map"
    MENU = "menu"
    WORLDBUILDER = "worldbuilder"


CONTEXT_SIGHTS = {"menu": Sight.MENU, "worldbuilder": Sight.WORLDBUILDER}
NOT_IN_A_GAME = (Sight.NO_MAP, Sight.MENU, Sight.WORLDBUILDER)   # the console answered and no game is up


@dataclasses.dataclass(frozen=True)
class Look:
    state: Sight
    obs: Obs | None = None   # set exactly when `state` is MAP
    context: str | None = None   # the status's `context` key when it was read (menu, game, worldbuilder, or whatever AgentRepl said)


def look_of(o: Obs | None, answering: bool = True) -> Look:
    """A `Look` from an observation: the map, or (the console answering) no map, or (not answering) no answer."""
    if o is not None:
        return Look(Sight.MAP, o)
    return Look(Sight.NO_MAP if answering else Sight.NO_ANSWER)


PROBE_CODE = ("g = gc.getGame()\nm = gc.getMap()\np = g.getActivePlayer()\nw = m.getGridWidth()\nh = m.getGridHeight()\n"
              "n = 0\nt = 0\nif p >= 0:\n    n = gc.getPlayer(p).getNumUnits()\n"
              "for x in range(w):\n    if not m.plot(x, h - 3).isWater():\n        t += 1\n"
              "print('w=%d' % w)\nprint('h=%d' % h)\nprint('active=%d' % p)\nprint('turn=%d' % g.getGameTurn())\n"
              "print('units=%d' % n)\nprint('top=%d' % t)\nprint('script=%s' % m.getMapScriptName())\n")


def probe_code(plots: list[tuple[int, int]] | None = None) -> str:
    """The read-only request: map size, units, land in the top row, the map script, and (when `plots` is given) how many of
    those plots hold a unit. Only get* names, so the read-only checker accepts it."""
    extra = ""
    if plots:
        extra = (f"k = 0\nfor (px, py) in {[(int(x), int(y)) for x, y in plots]!r}:\n"
                 "    if m.plot(px, py).getNumUnits() > 0:\n        k += 1\nprint('marked=%d' % k)\n")
    return PROBE_CODE + extra


def parse_obs(text: str) -> Obs | None:
    kv = dict(re.findall(r"^(\w+)=(.*)$", text, re.M))
    try:
        return Obs(int(kv["w"]), int(kv["h"]), int(kv["active"]), int(kv["turn"]), int(kv["units"]), int(kv["top"]),
                   kv.get("script", "").strip(), int(kv.get("marked", -1)))
    except (KeyError, ValueError):
        return None


class Env(Protocol):
    """Everything a session touches outside itself; tests give it a fake."""

    def look(self, plots: list[tuple[int, int]] | None = None) -> Look: ...    # tri-state: no answer, no map, map
    def observe(self, plots: list[tuple[int, int]] | None = None) -> Obs | None: ...   # the map of `look`, else None
    def console_status(self) -> tuple[str, str]: ...        # ("ok" | "rejected" | "off" | "waiting", detail)
    def log_name(self) -> str: ...
    def run_tty(self, argv: list[str]) -> int: ...
    def log_text(self) -> str: ...
    def capture(self, name: str) -> int: ...
    def run(self, argv: list[str]) -> tuple[int, str]: ...   # the exit code and stdout with stderr merged
    def ask(self, prompt: str) -> str: ...
    def say(self, text: str) -> None: ...
    def game_running(self) -> bool: ...
    def game_standing(self, run_dir: pathlib.Path) -> own_game.Standing: ...   # whether the game that is up is that run's own
    def sleep(self, seconds: float) -> None: ...
    def now(self) -> float: ...
    def rss_kb(self) -> int | None: ...
    def comm(self) -> str | None: ...
    def reveal_all(self, w: int, h: int) -> str: ...


class ReplEnv(Env, Protocol):
    """What a flow that saves, plays and verifies through AgentRepl needs beyond `Env`."""

    def request(self, code: str, write: bool = False, timeout: float = 30.0, no_budget: bool = False) -> tuple[int, str, str]: ...
    def pyerr_text(self) -> str | None: ...                 # the live PythonErr.log, None when it cannot be read
    def pydbg_text(self) -> str: ...                        # the live PythonDbg.log of this launch ("" when none): no console needed
    def ini_text(self) -> str | None: ...                   # CivilizationIV.ini (read only), None when unreadable
    def docs_logs_dir(self) -> pathlib.Path | None: ...     # the game's Logs folder (PythonDbg.log, PythonErr.log)
    def save_target(self, name: str, folder: str = "single") -> tuple[pathlib.Path, str]: ...   # (host file, game-visible path)
    def popen(self, argv: list[str]) -> "subprocess.Popen": ...


# ------------------------------------------------------------------------------------------------ the loader log of a launch

def log_stamp(path: pathlib.Path) -> float | None:
    """The start time (UTC epoch) in a loader log's name, civ4ml-version-20261202T054154Z-0000000336.log; None if absent."""
    m = re.search(r"-(\d{8}T\d{6})Z-", path.name)
    if not m:
        return None
    import calendar
    return float(calendar.timegm(time.strptime(m.group(1), "%Y%m%dT%H%M%S")))


def launch_logs(files: list[pathlib.Path], since: float) -> list[pathlib.Path]:
    """The loader logs written by the launch that began at `since` (epoch): never an earlier launch's file."""
    out = []
    for f in files:
        stamp = log_stamp(f)
        if stamp is None:
            try:
                stamp = f.stat().st_mtime
            except OSError:
                continue
        if in_launch(stamp, since):
            out.append(f)
    return out


def newest_launch_log(game_dir: pathlib.Path, since: float) -> pathlib.Path | None:
    import placement
    files = launch_logs(placement.log_files(game_dir), since)
    return files[-1] if files else None


# ------------------------------------------------------------------------------------------------ the real world

class RealEnv:
    def __init__(self, repl, game_dir: pathlib.Path, cap_dir: pathlib.Path, launch_epoch: float | None = None):
        import types

        import common
        import saves
        s = types.SimpleNamespace(SAVE_EXT=saves.SAVE_EXT, game_running=common.game_running, game_state=common.game_state)
        self.s, self.repl, self.game_dir, self.cap_dir = s, repl, game_dir, cap_dir
        self.launch_epoch = time.time() if launch_epoch is None else launch_epoch

    def mark_launch(self) -> None:
        """A new launch begins now: only loader logs written from here on are this launch's."""
        self.launch_epoch = time.time()

    def status(self) -> dict[str, str] | None:
        """AgentRepl's status fields (a read, no request), or None when the status cannot be read or is stale (the heartbeat is
        old, or the console is off). A console client with no status reader (a test double) is never asked; see ``context``."""
        reader = getattr(self.repl, "status_fields", None)
        if reader is None:
            return None
        rc, fields = reader()
        return fields if rc == 0 and fields else None

    def context(self) -> str | None:
        """The status's `context` key (menu, game, worldbuilder), None when it cannot be read: a stale or missing status, a client with
        no status reader, or a status without the key. None is "not known" and never "at the main menu"."""
        fields = self.status()
        return None if fields is None else fields.get("context")

    def look(self, plots: list[tuple[int, int]] | None = None) -> Look:
        """What the console says, told apart five ways. With a status reader the `context` key decides first: `menu` and `worldbuilder`
        are MENU and WORLDBUILDER and NO request is sent there (only a game answers the probe and every other game read); a status that
        is stale or has no context is NO_ANSWER; only `game` goes on to the probe. The probe (and a client with no status reader) tells
        three ways: a failed or unreadable request is NO_ANSWER (not "at the menu"); an answer with width 0 is NO_MAP; anything else is
        the map."""
        context = None
        if getattr(self.repl, "status_fields", None) is not None:
            fields = self.status()
            if fields is None:
                return Look(Sight.NO_ANSWER)
            context = fields.get("context")
            if context in CONTEXT_SIGHTS:
                return Look(CONTEXT_SIGHTS[context], context=context)
            if context != "game":
                return Look(Sight.NO_ANSWER, context=context)
        rc, out, _err = self.repl.request(probe_code(plots), timeout=8)
        o = parse_obs(out) if rc == 0 else None
        if o is None:
            return Look(Sight.NO_ANSWER, context=context)
        return Look(Sight.MAP, o, context) if o.w > 0 else Look(Sight.NO_MAP, context=context)

    def observe(self, plots: list[tuple[int, int]] | None = None) -> Obs | None:
        return self.look(plots).obs

    def console_status(self) -> tuple[str, str]:
        context = self.context()
        if context in CONTEXT_SIGHTS:   # the console answers at the menu and in WorldBuilder: its status says so, and no game request is sent there
            return "ok", ""
        rc, out, err = self.repl.request(PROBE_CODE, timeout=8)
        text = (err or out).strip().splitlines()
        detail = text[-1][:300] if text else ""
        if rc == 0:
            # The marker-plot variant has a loop and getNumUnits the base probe lacks: a refusal (exit 5) comes before any
            # execution, so it can be told now, whatever the game holds. Any other answer is not a refusal.
            rc2, out2, err2 = self.repl.request(probe_code([(0, 0)]), timeout=8)
            if rc2 == 5:
                d2 = ((err2 or out2).strip().splitlines() or [""])[-1][:300]
                return "rejected", f"the console refused the marker-plot probe request (exit 5): {d2}"
            return "ok", ""
        if rc == 5:
            return "rejected", f"the console refused the probe request (exit 5): {detail}"
        if rc == 4:
            return "off", f"the AgentRepl console is switched off (exit 4): {detail}"
        return "waiting", f"exit {rc}: {detail}"

    def _log_path(self) -> pathlib.Path | None:
        return newest_launch_log(self.game_dir, self.launch_epoch)

    def log_text(self) -> str:
        f = self._log_path()
        try:
            return f.read_text(errors="replace") if f else ""
        except OSError:
            return ""

    def log_name(self) -> str:
        f = self._log_path()
        return f.name if f else ""

    def capture(self, name: str) -> int:
        return subprocess.run([str(DISPATCHER), "spike", "capture", "--out-dir", str(self.cap_dir), "--name", capture_name(name),
                               "--method", "import"], capture_output=True, text=True).returncode

    def run(self, argv: list[str]) -> tuple[int, str]:
        run = signal_hold.run_child if signal_hold.changes_the_profile(argv) else subprocess.run
        p = run(argv, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=None)
        return p.returncode, p.stdout

    def popen(self, argv: list[str]) -> subprocess.Popen:
        """A command that runs in the background (the held launch): its own session, so a signal to this script does not
        reach it, and nothing here ever signals it."""
        return subprocess.Popen(argv, start_new_session=True)

    def request(self, code: str, write: bool = False, timeout: float = 30.0, no_budget: bool = False) -> tuple[int, str, str]:
        """One AgentRepl request. Write mode is passed on only when asked; the game side still refuses it unless the operator
        switched it on (ENABLE_WRITE). `no_budget` (write mode, protocol 4): no in-game execution budget, for a long engine
        action; `timeout` is then the one bound on the wait."""
        if no_budget:
            return self.repl.request(code, timeout=timeout, write=True, no_budget=True)
        return self.repl.request(code, timeout=timeout, write=write)

    def _launch(self):
        return default_launch()

    def docs_logs_dir(self) -> pathlib.Path | None:
        """The game's `Logs` folder in its documents folder (under the Wine prefix: My Games/Beyond the Sword/Logs), None when the
        launch cannot be resolved. PythonDbg.log and PythonErr.log are there for stock BTS and for a mod alike."""
        try:
            return self._launch().docs / "Logs"
        except Exception:  # noqa: BLE001 - an unresolvable launch reads as "cannot be read"
            return None

    def map_search_dirs(self) -> list[pathlib.Path]:
        """The folders the game looks a quickstart map script up in (`guided.quickstart.map_search_dirs`: the game folders of the launch, the
        profile's documents folder and the installed mod from `[paths] mod_root`), for the preflight that runs after the profile is applied and
        before the launch. Raises when the launch cannot be resolved (a refusal, never a guess)."""
        import config

        from . import quickstart
        launch = self._launch()
        mod = config.mod_root(None)
        return quickstart.map_search_dirs(launch.game_dir, launch.docs, mod)

    def pyerr_text(self) -> str | None:
        """The game's live `PythonErr.log` (the Logs folder of the launch's documents folder), None when it cannot be read.
        A file that does not exist yet reads as the empty string: the game writes it when a Python error happens."""
        d = self.docs_logs_dir()
        if d is None:
            return None
        f = d / "PythonErr.log"
        try:
            return f.read_text(errors="replace") if f.is_file() else ("" if f.parent.is_dir() else None)
        except OSError:
            return None

    def pydbg_text(self) -> str:
        """The live `PythonDbg.log` of THIS launch (what the map script's `print` writes, with logging on), "" when it is not
        there yet or is older than the launch: the game starts the file anew at its start, and the file of the previous run is
        never this launch's evidence (the same rule as the loader log)."""
        d = self.docs_logs_dir()
        f = d / "PythonDbg.log" if d is not None else None
        try:
            if f is None or not f.is_file() or not in_launch(f.stat().st_mtime, self.launch_epoch):
                return ""
            return f.read_text(errors="replace")
        except OSError:
            return ""

    def ini_text(self) -> str | None:
        """The game's `CivilizationIV.ini` (read only), None when it cannot be read."""
        try:
            return self._launch().ini.read_text(errors="replace")
        except Exception:  # noqa: BLE001
            return None

    def save_target(self, name: str, folder: str = "single") -> tuple[pathlib.Path, str]:
        """The file a save of this name would be (in the game's Saves/<folder>) and the path the game sees it under."""
        import launch as L
        launch = default_launch()
        host = launch.docs / "Saves" / folder / (name + self.s.SAVE_EXT)
        win = L.windows_path_for_game(host, launch.compatdata, [])
        if win is None:
            raise ValueError(f"{host} is not inside the game's prefix: the game cannot be told to save there")
        return host, win

    def run_tty(self, argv: list[str]) -> int:
        """A tool that asks the operator on the terminal (place-markers' PLACE): nothing is captured, so stdin and stdout stay the tty."""
        return subprocess.run(argv).returncode

    def ask(self, prompt: str) -> str:
        try:
            return input(prompt + " ")
        except EOFError:
            return ""

    def say(self, text: str) -> None:
        print(text, flush=True)

    def game_running(self) -> bool:
        return self.s.game_running()

    def game_standing(self, run_dir: pathlib.Path) -> own_game.Standing:
        """Whether the game that is up is the one the run of `run_dir` launched (`own_game.standing`): read only, no console needed."""
        return own_game.standing(run_dir)

    def new_minidumps(self) -> list[tuple[str, float, int]]:
        """Read only: every `MiniDump-*.dmp` in the game folder's root written since this launch began, as (path, mtime epoch, size bytes), oldest first.
        The game writes its crash dump there; nothing here moves, opens beyond a stat, or deletes one."""
        out = []
        try:
            for f in self.game_dir.glob("MiniDump-*.dmp"):
                st = f.stat()
                if st.st_mtime >= self.launch_epoch - 1.0:
                    out.append((str(f), st.st_mtime, st.st_size))
        except OSError:
            pass
        return sorted(out, key=lambda t: t[1])

    def session_end(self) -> tuple[str, str]:
        """How this launch's loader session ended (`loader_logs.session_end`): ("clean" | "unclean" | "unknown", why). Read only."""
        import loader_logs
        return loader_logs.session_end(self.game_dir, self.launch_epoch)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def now(self) -> float:
        return time.time()

    def _pid(self) -> int | None:
        st = self.s.game_state()
        return st.pids[0] if st.pids else None

    def rss_kb(self) -> int | None:
        pid = self._pid()
        try:
            m = re.search(r"^VmRSS:\s+(\d+) kB", pathlib.Path(f"/proc/{pid}/status").read_text(), re.M)
        except (OSError, TypeError):
            return None
        return int(m.group(1)) if m else None

    def comm(self) -> str | None:
        pid = self._pid()
        try:
            return pathlib.Path(f"/proc/{pid}/comm").read_text().strip()
        except (OSError, TypeError):
            return None

    def reveal_all(self, w: int, h: int) -> str:
        rows, y, total = max(1, 1500 // w), 0, 0
        while y < h:
            y1 = min(h, y + rows)
            plots = [(x, yy) for yy in range(y, y1) for x in range(w)]
            rc, out = self.repl.reveal(plots)
            n = len(re.findall(r"^revealed \d+ \d+ 1$", out, re.M))
            if rc != 0 or n != len(plots):
                return f"FAILED at row {y}: rc={rc}"
            total += n
            y = y1
        return f"revealed {total} of {w * h} plots (in memory, never saved)"

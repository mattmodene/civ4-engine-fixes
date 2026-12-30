"""The AgentRepl console of civ4-debug-tools, as the harness uses it: the client (``civ4dbg.py exec``), the owner's switch, the status the
runs decide on, the currency of the installed module, and ``civ4-test repl install`` (CEF-007: the installer moved out of the old
session install).

``repl install`` runs civ4-debug-tools' own ``tools/agentrepl_install.py install --mod-dir <mod>`` (``--dry-run`` under the harness's own).
That installer places AgentRepl.py in the installed mod, adds exactly one init.xml line and never creates ENABLE or ENABLE_WRITE; it is
idempotent, so the same command is also the update. A game-running check comes immediately before it writes. ``repl on [--write]`` stays
the owner's switch (it needs a terminal). Standard library only.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import config  # noqa: E402
import launch as L  # noqa: E402
import mods  # noqa: E402
import own_game  # noqa: E402
from common import EXIT_OK, EXIT_RUNNING, HarnessError, game_running  # noqa: E402
from config import ConfigError  # noqa: E402
from guided.status import write_mode_off_text  # noqa: E402
from launch import RunError  # noqa: E402

EXIT_USAGE, EXIT_REFUSED, EXIT_REPL = 2, 4, 12


def debug_tools(args: argparse.Namespace) -> pathlib.Path:
    return config.need(config.debug_tools(getattr(args, "debug_tools", None)), "civ4-debug-tools checkout",
                       "--debug-tools", config.ENV_DEBUG_TOOLS, "debug_tools")


def mod_root(args: argparse.Namespace) -> pathlib.Path:
    """The installed mod: ``--mod-root``, ``CIV4_MOD_ROOT``, ``[paths] mod_root``, else ``<game folder>/Mods/<mod name>``
    from the launch the other options resolve."""
    given = config.mod_root(getattr(args, "mod_root", None))
    if given is not None:
        return given
    name = getattr(args, "mod_name", None)
    if name:
        try:
            return L.resolve_launch(args).game_dir / "Mods" / name
        except RunError:
            pass
    raise ConfigError("no installed mod: pass --mod-root, set " + config.ENV_MOD_ROOT +
                      ", or set `mod_root` under [paths] in " + config.ini_path().name)


def repl_exchange(args: argparse.Namespace) -> pathlib.Path:
    """The AgentRepl exchange folder of the installed mod (the layout of civ4-debug-tools' agentrepl_install.paths)."""
    return mod_root(args) / "UserSettings" / "AgentRepl"


def switch_tool(args: argparse.Namespace) -> pathlib.Path:
    """civ4-debug-tools' owner switch for the AgentRepl console (``status``, ``on``, ``off``)."""
    return debug_tools(args) / "tools" / "agentrepl_switch.py"


def switch_argv(args: argparse.Namespace, *sub: str) -> list[str]:
    return [sys.executable, "-I", str(switch_tool(args)), *sub, "--mod-root", str(mod_root(args))]


def parse_repl_status(text: str) -> dict[str, str]:
    """The fields of `civ4-test repl status` this tool decides on."""
    out = {}
    for raw in text.splitlines():
        for key in ("installed", "exchange safe", "ENABLE_WRITE", "ENABLE", "heartbeat", "module current", "menu entry"):
            if raw.startswith(key + ":"):
                out.setdefault(key, raw.split(":", 1)[1].strip())
                break
    return out


def repl_problems(fields: dict[str, str], need_write: bool) -> list[str]:
    on_cmd = "civ4-test repl on --write"
    probs = []
    if not fields.get("installed", "").startswith("yes"):
        probs.append("AgentRepl is not installed in the mod (the owner installs it with civ4-debug-tools' "
                     "tools/agentrepl_install.py install --mod-dir <mod>)")
    elif fields.get("menu entry") == "no":   # installed, but its content has no onMenuTick: the menu pump could not reach the console
        probs.append(AGENTREPL_TOO_OLD)
    if fields.get("exchange safe", "") != "yes":
        probs.append(f"the AgentRepl exchange directory is not safe: {fields.get('exchange safe', 'unknown')}")
    if fields.get("ENABLE") != "True":
        probs.append(f"AgentRepl is switched off: the owner runs `{on_cmd}` (it needs a real terminal)")
    off = write_mode_off_text(fields.get("ENABLE_WRITE")) if need_write else None
    if off:   # a run that needs write mode stops at its start (CEF-005 item 13)
        probs.append(off)
    return probs


AGENTREPL_REL = "Assets/Python/BUG/AgentRepl.py"        # where civ4-debug-tools' installer puts the module in the mod


AGENTREPL_TOO_OLD = ("AgentRepl is too old for the menu pump (no onMenuTick): reinstall it with `civ4-test repl install` "
                     "(civ4-debug-tools' agentrepl_install.py install --mod-dir <mod>)")


AGENTREPL_WORDS = ("current", "stale", "too-old", "missing", "unknown")


_MENU_ENTRY = re.compile(rb"^def onMenuTick\b", re.MULTILINE)


_MODULE_READ_CAP = 4 * 1024 * 1024


def installed_menu_entry(installed: pathlib.Path) -> bool | None:
    """Whether the installed AgentRepl.py defines `onMenuTick` (a line starting `def onMenuTick`): the one rule of task A1 for "too-old", decided
    from the installed file alone, so it holds with no civ4-debug-tools checkout configured. None when the file cannot be read."""
    try:
        if installed.stat().st_size > _MODULE_READ_CAP:
            return None
        return _MENU_ENTRY.search(installed.read_bytes()) is not None
    except OSError:
        return None


def module_current_word(mod: pathlib.Path, tools: pathlib.Path) -> str:
    """`yes`, `no` or `unknown`: the `module current:` line of civ4-debug-tools' published `agentrepl_switch.py status --mod-root <mod>` (CDT-002
    item 12, the currency report; it compares the installed file's SHA-256 with the installer's own source). Read from that tool's output only: none of
    its code is imported. `unknown` when the tool is not there, fails, times out or says nothing."""
    tool = pathlib.Path(tools) / "tools" / "agentrepl_switch.py"
    if not tool.is_file():
        return "unknown"
    try:
        done = subprocess.run([sys.executable, "-I", str(tool), "status", "--mod-root", str(mod)], capture_output=True, text=True,
                              errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return parse_repl_status(done.stdout + done.stderr).get("module current", "unknown")


def agentrepl_currency(mod: pathlib.Path | None, tools: pathlib.Path | None) -> str:
    """Whether the AgentRepl installed in the mod is the installer's current one, judged by CONTENT (its protocol `version` stays "4" when an
    entry point is added, CDT-002): "missing" (no regular file at `<mod>/Assets/Python/BUG/AgentRepl.py`) and "too-old" (no `def onMenuTick`
    line) are decided from the installed file alone, with or without a civ4-debug-tools checkout; then "stale" (a different SHA-256 from
    the installer's source) or "current", read from the checkout's published `status` output (`module current:`), and "unknown" when there
    is no mod, no checkout configured, or that output says nothing."""
    if mod is None:
        return "unknown"
    installed = pathlib.Path(mod) / AGENTREPL_REL
    if installed.is_symlink() or not installed.is_file():
        return "missing"
    if installed_menu_entry(installed) is False:
        return "too-old"
    if tools is None:
        return "unknown"
    return {"yes": "current", "no": "stale"}.get(module_current_word(pathlib.Path(mod), pathlib.Path(tools)), "unknown")


def agentrepl_report(args: argparse.Namespace) -> list[str]:
    """What `status` prints about AgentRepl: the word, and for `too-old` and `missing` a WARN line (a warning only: never a STOP, and the
    exit code is not changed)."""
    try:
        mod = mod_root(args)
    except ConfigError:
        mod = None
    tools = config.debug_tools(getattr(args, "debug_tools", None))
    word = agentrepl_currency(mod, tools)
    lines = [f"AgentRepl: {word}"]
    if word == "too-old":
        lines.append("WARN: " + AGENTREPL_TOO_OLD.replace("<mod>", str(mod)))
    elif word == "missing":
        lines.append(f"WARN: AgentRepl is not installed in the mod, so the menu pump cannot reach the console: `civ4-test repl install` (mod {mod})")
    return lines


def install_agentrepl(args: argparse.Namespace) -> int:
    """``civ4-test repl install [--dry-run]``: run ``<civ4-debug-tools>/tools/agentrepl_install.py install --mod-dir <mod>`` (with
    ``--dry-run`` under the harness's own). A failure prints the installer's output verbatim and exits 12 ("AgentRepl not ready")."""
    try:
        installer = debug_tools(args) / "tools" / "agentrepl_install.py"
        mod = mod_root(args)
    except ConfigError as exc:
        print(f"repl install: AgentRepl not ready: {exc}", file=sys.stderr)
        return EXIT_REPL
    if not installer.is_file():
        print(f"repl install: AgentRepl not ready: {installer} does not exist", file=sys.stderr)
        return EXIT_REPL
    dry = bool(getattr(args, "dry_run", False))
    if not dry and game_running():   # immediately before the installer writes into the mod
        print("repl install: the game is running (close it first); AgentRepl was not installed", file=sys.stderr)
        return EXIT_RUNNING
    argv = [sys.executable, "-I", str(installer), "install", "--mod-dir", str(mod), *(["--dry-run"] if dry else [])]
    done = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=300)
    text = (done.stdout + done.stderr).rstrip()
    if done.returncode != 0:
        print(f"repl install: the AgentRepl installer failed (exit {done.returncode}); its output, verbatim:", file=sys.stderr)
        print(text, file=sys.stderr)
        return EXIT_REPL
    print(f"repl install: AgentRepl installer{' (DRY RUN: its plan)' if dry else ''}: python3 -I {installer} install --mod-dir {mod}"
          + (" --dry-run" if dry else ""))
    for line in text.splitlines():
        print(f"    {line}")
    return EXIT_OK


class Repl:
    """The civ4-debug-tools client (`civ4dbg.py exec`) for one exchange directory; the protocol is that tool's.

    Every request to the game goes through `_run`, which asks `own_game.drive_gate` first: while a harness run holds the run lock (or for
    `run_dir`, the run whose game this client is for) only the run's own, proven game is sent anything. Another game raises
    `own_game.NotOwnGame`; no game, or a launch that is not finished, is "no answer" (exit 3). `--status` reads a file and is not gated.

    With `single_player_only` set (the two-run replay) `_run` also holds back every write: the game is asked its kind first, each time, and a
    write goes to a single-player game only (`write_refusal`; no answer is asked again for a bounded time, `settled_kind`). A write held back is "no answer" too (exit 3, "nothing was sent to the game")."""

    single_player_only = False
    menu_write: str | None = None   # the one write request that may also go to the main menu, where no game is loaded
    kind_wait, kind_poll = 20.0, 1.0   # seconds: how long a game that does not say its kind is asked again, and how often

    PROBE = ("g = gc.getGame()\nm = gc.getMap()\np = g.getActivePlayer()\n"
             "print('turn=%d' % g.getGameTurn())\nprint('active=%d' % p)\n"
             "print('autoplay=%d' % g.getAIAutoPlay(p))\n"
             "print('grid_w=%d' % m.getGridWidth())\nprint('grid_h=%d' % m.getGridHeight())\n")

    def __init__(self, civ4dbg: pathlib.Path, exchange: pathlib.Path, timeout: float = 30.0, run_dir: pathlib.Path | None = None):
        self.run_dir = run_dir
        self.civ4dbg = civ4dbg
        self.exchange = exchange
        self.timeout = timeout

    def argv(self, *extra: str) -> list[str]:
        return [sys.executable, "-I", str(self.civ4dbg), "exec", "--dir", str(self.exchange), *extra]

    def _run(self, *extra: str, wait: float | None = None) -> tuple[int, str, str]:
        """One `civ4dbg exec` call. `wait` is the request timeout the call was given (default: this client's), from which
        the outer limit on the subprocess is taken (30 s more), so a longer request is not cut off by the shorter default."""
        if extra != ("--status",):
            why = own_game.drive_gate(self.run_dir)
            if why is None and self.single_player_only and "--write" in extra:
                why = self.write_refusal(extra[-1])
            if why is not None:
                return 3, "", f"nothing was sent to the game: {why}"
        return self._send(*extra, wait=wait)

    def kind(self) -> str:
        """The kind of the loaded game (`parse_kind`), asked now; "unknown" when it does not say. Read only."""
        rc, out, _err = self.request(kind_code())
        return parse_kind(out) if rc == 0 else "unknown"

    def settled_kind(self) -> str:
        """`kind`, asked again while it is "unknown" and a game is up, for at most `kind_wait` seconds (and the request that is out then): one
        missed answer decides nothing. "menu" when the status says so meanwhile. Any other kind is the answer at once."""
        deadline = time.monotonic() + self.kind_wait
        while True:
            rc, fields = self.status_fields()
            kind = "menu" if rc == 0 and fields.get("context") == "menu" else self.kind()
            if kind != "unknown" or time.monotonic() >= deadline or not game_running():
                return kind
            time.sleep(self.kind_poll)

    def write_refusal(self, code: str) -> str | None:
        """Why the write request `code` may not be sent under `single_player_only`; None when it may."""
        kind = self.settled_kind()
        if kind == "menu":
            return None if code == self.menu_write else "the game is at its main menu: no game is loaded to write to"
        return None if kind == "single" else f"the game is not a single-player game (kind {kind}): no write request may reach it"

    def _send(self, *extra: str, wait: float | None = None) -> tuple[int, str, str]:
        """The exchange itself, ungated: only `_run` calls it. The client runs in a session of its own, so a Ctrl-C at the terminal reaches this
        process only: it must not cut the quit request short."""
        try:
            p = subprocess.run(self.argv(*extra), capture_output=True, text=True, start_new_session=True,
                               timeout=(self.timeout if wait is None else wait) + 30)
        except subprocess.TimeoutExpired:
            return 3, "", "civ4dbg exec did not return"
        return p.returncode, p.stdout, p.stderr

    def request(self, code: str, *, timeout: float | None = None, budget: float | None = None,
                write: bool = False, no_budget: bool = False) -> tuple[int, str, str]:
        """Run `code` in the loaded game and return civ4dbg's (exit code, stdout, stderr). By default the request is
        read-only (it never passes `--write`). `write=True` passes `--write` and nothing more: only the owner switches
        AgentRepl's write mode on (`ENABLE_WRITE`), and the game side refuses a write request while it is off, so this
        argument cannot open it; callers use it only for a step the operator has been asked about. `timeout` is the seconds
        to wait for the reply (default: this client's); `budget` is the in-game execution budget in seconds civ4dbg
        passes as `--budget` (default: civ4dbg's own). The public way to ask for a request that needs a non-default
        timeout or budget (the row census) or write mode (the multi-map size switch).

        `no_budget=True` passes `--no-budget` (AgentRepl protocol 4, write mode only): the code runs with no in-game
        execution budget, for one long engine action (a map generation, a save) whose callbacks into Python the budget's
        tracer would otherwise interrupt with a Timeout. It needs `write=True` and an explicit `timeout` (the only bound
        on the wait); a game whose AgentRepl is older answers with a reinstall message (exit 3) and nothing runs."""
        wait = self.timeout if timeout is None else timeout
        if no_budget and (not write or timeout is None or budget is not None):
            raise ValueError("no_budget needs write=True and an explicit timeout, and excludes budget")
        extra = (["--write"] if write else []) + ["--timeout", str(wait)]
        if budget is not None:
            extra += ["--budget", str(budget)]
        if no_budget:
            extra += ["--no-budget"]
        return self._run(*extra, "-c", code, wait=wait)

    def status(self) -> tuple[int, str | None]:
        """(exit code of `exec --status`, the session token the game published), the token None when absent."""
        rc, out, _err = self._run("--status")
        m = re.search(r"^session: (\S+)$", out, re.M)
        return rc, (m.group(1) if m else None)

    def status_fields(self) -> tuple[int, dict[str, str]]:
        """(exit code of `exec --status`, every `key: value` line it printed). Read only: `--status` reads the game's
        status.txt and sends no request. Exit 0 means the heartbeat is fresh and the console is on; the fields are
        returned whatever the exit code, so a caller can tell a stale heartbeat from an old AgentRepl."""
        rc, out, _err = self._run("--status")
        fields: dict[str, str] = {}
        for line in out.splitlines():
            key, sep, value = line.partition(": ")
            if sep:
                fields.setdefault(key, value.strip())
        return rc, fields

    def probe(self) -> dict[str, int] | None:
        rc, out, _err = self._run("--timeout", str(self.timeout), "-c", self.PROBE)
        if rc != 0:
            return None
        vals = dict(re.findall(r"^(\w+)=(-?\d+)$", out, re.M))
        return {k: int(v) for k, v in vals.items()}

    # The profile's identity type (mods.py; for C2C: C2C_ERA_PREHISTORIC, which exists only in C2C's XML) has index -1 in
    # a game without that mod. Every attribute is a get*, so read-only mode allows it.
    @staticmethod
    def identify_code() -> str:
        """The request that asks the loaded game what it is. The identity line is asked only when the mod target has an
        identity type; a mod target without one (the plain game) gets no ``mod_era`` line, so nothing can pass as the mod."""
        identity = mods.current().identity_type
        return ("m = gc.getMap()\nprint('mapscript=%s' % m.getMapScriptName())\n"
                + (f"print('mod_era=%d' % gc.getInfoTypeForString('{identity}'))\n" if identity else "")
                + "print('buildings=%d' % gc.getNumBuildingInfos())\n"
                "print('grid_w=%d' % m.getGridWidth())\nprint('grid_h=%d' % m.getGridHeight())\n")

    def identify(self) -> dict[str, object] | None:
        """What the loaded game is: its map script, the mod-only type's index (-1 without the mod), the building count."""
        rc, out, _err = self._run("--timeout", str(self.timeout), "-c", self.identify_code())
        if rc != 0:
            return None
        got: dict[str, object] = {}
        for key, value in re.findall(r"^(\w+)=(.*)$", out, re.M):
            got[key] = int(value) if re.fullmatch(r"-?\d+", value) else value.strip()
        return got

    def autoplay(self, turns: int) -> tuple[int, str]:
        code = (f"g = gc.getGame()\np = g.getActivePlayer()\ng.setAIAutoPlay(p, {int(turns)})\n"
                "print('autoplay=%d' % g.getAIAutoPlay(p))\n")
        rc, out, err = self._run("--write", "--timeout", str(self.timeout), "-c", code)
        return rc, (out + err).strip()

    def save_game(self, win_path: str) -> tuple[int, str]:
        """Save the loaded game as `win_path` (a game-visible path), refusing in game too if it exists."""
        if "'" in win_path or "\n" in win_path:
            raise HarnessError(f"save path not usable in a request: {win_path!r}", EXIT_USAGE)
        quoted = win_path.replace("\\", "\\\\")
        code = (f"import os\np = '{quoted}'\nif os.path.exists(p):\n    print('exists')\nelse:\n"
                "    gc.getGame().saveGame(p)\n    print('saved')\n")
        rc, out, err = self._run("--write", "--timeout", str(self.timeout), "-c", code)
        return rc, (out + err).strip()

    # ---- marker placement (FIX-001, "The Deterministic Overlay-Alignment Test"). Every request is a few lines made
    # from validated integers and one validated name; the reads use only names the read-only checker allows (plot,
    # isWater, isPeak, get*), the two writes need write mode, and nothing here touches the active player, the turn or
    # the autoplay. [gap] The writes' names (setRevealed, initUnit, CvPythonExtensions' UnitAITypes and DirectionTypes)
    # are the game's documented Python API, but no request here has run in the game yet: the first run settles them.

    @staticmethod
    def _plots_literal(plots: list[tuple[int, int]]) -> str:
        return "[" + ", ".join(f"({int(x)}, {int(y)})" for x, y in plots) + "]"

    def land_around(self, targets: list[tuple[int, int]], radius: int) -> set[tuple[int, int]] | None:
        """The land plots (not water, not a peak) within `radius` plots (a square) of each target; None when the game
        did not answer. Read only."""
        code = (f"m = gc.getMap()\nR = {int(radius)}\nfor (tx, ty) in {self._plots_literal(targets)}:\n"
                "    for dx in range(-R, R + 1):\n        for dy in range(-R, R + 1):\n"
                "            x = tx + dx\n            y = ty + dy\n"
                "            if x >= 0 and y >= 0 and x < m.getGridWidth() and y < m.getGridHeight():\n"
                "                p = m.plot(x, y)\n                if not p.isWater() and not p.isPeak():\n"
                "                    print('land %d %d' % (x, y))\n")
        rc, out, _err = self._run("--timeout", str(self.timeout), "-c", code)
        if rc != 0:
            return None
        return {(int(a), int(b)) for a, b in re.findall(r"^land (\d+) (\d+)$", out, re.M)}

    def unit_type(self, name: str) -> int | None:
        """The index of a unit type by its XML name (-1 when the game has none); None when the game did not answer."""
        if not re.fullmatch(r"[A-Z0-9_]+", name):
            raise HarnessError(f"unit type name not usable in a request: {name!r}", EXIT_USAGE)
        rc, out, _err = self._run("--timeout", str(self.timeout), "-c",
                                  f"print('unit=%d' % gc.getInfoTypeForString('{name}'))\n")
        m = re.search(r"^unit=(-?\d+)$", out, re.M)
        return int(m.group(1)) if rc == 0 and m else None

    def reveal(self, plots: list[tuple[int, int]]) -> tuple[int, str]:
        """Reveal the plots for the active player's team (write mode). One `revealed X Y 1` line per plot."""
        code = ("g = gc.getGame()\nt = gc.getPlayer(g.getActivePlayer()).getTeam()\nm = gc.getMap()\n"
                f"for (x, y) in {self._plots_literal(plots)}:\n    m.plot(x, y).setRevealed(t, True, False, -1)\n"
                "    print('revealed %d %d %d' % (x, y, m.plot(x, y).isRevealed(t, False)))\n")
        rc, out, err = self._run("--write", "--timeout", str(self.timeout), "-c", code)
        return rc, (out + err).strip()

    def create_units(self, unit: int, plots: list[tuple[int, int]]) -> tuple[int, str]:
        """One unit of type `unit` for the active player on each plot (write mode). One `unit X Y BEFORE AFTER` line
        per plot: the units on it before the request and after it."""
        code = ("import CvPythonExtensions as cpe\ng = gc.getGame()\npl = gc.getPlayer(g.getActivePlayer())\n"
                f"m = gc.getMap()\nfor (x, y) in {self._plots_literal(plots)}:\n"
                "    before = m.plot(x, y).getNumUnits()\n"
                f"    pl.initUnit({int(unit)}, x, y, cpe.UnitAITypes.NO_UNITAI, cpe.DirectionTypes.DIRECTION_SOUTH)\n"
                "    print('unit %d %d %d %d' % (x, y, before, m.plot(x, y).getNumUnits()))\n")
        rc, out, err = self._run("--write", "--timeout", str(self.timeout), "-c", code)
        return rc, (out + err).strip()


def in_game(repl, token_before: str | None) -> str | None:
    """'ingame' once AgentRepl answers from a game loaded AFTER our launch: a fresh heartbeat whose session token
    differs from the one published before the launch (a status.txt left by the previous game does not count)."""
    rc, token = repl.status()
    if rc == 0 and token is not None and token != token_before:
        return "ingame"
    return None


def kind_code() -> str:
    """Which kind of game is up: network, hotseat, play-by-email (read only)."""
    return ("g = gc.getGame()\nprint('network=%d' % g.isNetworkMultiPlayer())\nprint('hotseat=%d' % g.isHotSeat())\n"
            "print('pbem=%d' % g.isPbem())\n")


def parse_kind(text: str) -> str:
    """The kind `kind_code` printed; "unknown" unless all three answers are there, each 0 or 1."""
    kv = dict(re.findall(r"^(\w+)=(-?\d+)$", text, re.M))
    if any(kv.get(key) not in ("0", "1") for key in ("network", "hotseat", "pbem")):
        return "unknown"
    if kv.get("network") == "1":
        return "network"
    if kv.get("hotseat") == "1":
        return "hotseat"
    if kv.get("pbem") == "1":
        return "pbem"
    return "single"


def in_loaded_game(repl, token_before: str | None) -> str | None:
    """'ingame' once a NEW session (a token other than ``token_before``) reports ``context: game``: a game loaded after our launch.
    The main menu answers the console too, with ``context: menu``, and is not it."""
    rc, fields = repl.status_fields()
    session = fields.get("session")
    if rc == 0 and session is not None and session != token_before and fields.get("context") == "game":
        return "ingame"
    return None


class TurnNotPlayed(Exception):
    """One turn could not be ended and observed."""


def play_one_turn(repl, turn: int, bound: float, poll: float, clock, sleep, game_up) -> int:
    """End turn ``turn`` of a single-player game by one turn of AI autoplay and wait until it is over (the next turn, autoplay back to 0).
    Needs write mode. Returns the new turn number; raises TurnNotPlayed (never a second request, never a wait past ``bound`` seconds)."""
    rc, out, err = repl.request(kind_code())
    kind = parse_kind(out) if rc == 0 else "unknown"
    if kind != "single":
        raise TurnNotPlayed(f"the game is not a single-player game (kind {kind}): the turn is not played")
    rc, text = repl.autoplay(1)
    got = re.search(r"^autoplay=(-?\d+)\s*$", text, re.M)
    if rc != 0 or got is None or int(got.group(1)) <= 0:
        raise TurnNotPlayed(f"the autoplay was not set (civ4dbg exit {rc}: {text[-200:]})")
    start = clock()
    while True:
        seen = repl.probe()
        if seen is not None and seen.get("turn", turn) > turn and seen.get("autoplay") == 0:
            if seen["turn"] != turn + 1:
                raise TurnNotPlayed(f"the turn went from {turn} to {seen['turn']}: one turn was asked for")
            return turn + 1
        if not game_up():
            raise TurnNotPlayed("the game ended while the turn played")
        if clock() - start >= bound:
            raise TurnNotPlayed(f"the turn did not advance from {turn} within {bound:.0f} s (the game is still running)")
        sleep(poll)


def make_repl(args: argparse.Namespace) -> Repl:
    """The client for the mod the options name. `args.run_dir`, where a command has it, is the profile run whose game this is."""
    run_dir = getattr(args, "run_dir", None)
    return Repl(debug_tools(args) / "civ4dbg.py", repl_exchange(args), args.repl_timeout, pathlib.Path(run_dir) if run_dir else None)


def repl_status_text(args: argparse.Namespace) -> str:
    p = subprocess.run(switch_argv(args, "status"), capture_output=True, text=True)
    return p.stdout + p.stderr


def cmd_repl(args: argparse.Namespace) -> int:
    """``civ4-test repl status|on [--write]|off|install``: civ4-debug-tools' owner switch, run with this harness's mod root, and its
    installer. ``on`` is the owner's (the switch itself refuses without a terminal and a typed confirmation); its output and exit code
    pass through unchanged."""
    if args.repl_command == "install":
        return install_agentrepl(args)
    if args.repl_command == "on" and not sys.stdin.isatty():
        # the switch is the owner's: a script, a pipe or an agent shell is never the one that turns the console on
        print("spike: STOP: `repl on` is the owner's switch and needs a terminal on stdin; run `civ4-test repl on [--write]` yourself",
              file=sys.stderr)
        return EXIT_REFUSED
    argv = switch_argv(args, args.repl_command) + (["--write"] if getattr(args, "write", False) else [])
    return subprocess.run(argv, check=False).returncode

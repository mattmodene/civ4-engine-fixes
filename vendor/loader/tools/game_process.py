#!/usr/bin/env python3
"""tools/game_process.py

Purpose: the one "is the game running" detector (Linux /proc, with the lingering-launcher state), shared by every
         tool around the loader: civ4-engine-fixes vendors it (hash-verified), the container helper scripts
         import it, and the future civ4ml-manager reads it. The published civ4-debug-tools keeps its own
         standalone copy of the same rule.
Authors: Matt Modene (@mattmodene)

Standard library only. ``game_state`` classifies one /proc snapshot as running, lingering (no game process, but a
launcher or supervisor still names the exe: the game is starting or shutting down) or absent, and fails closed: an
unreadable or empty /proc (so also any host without /proc), or a process that exists but cannot be inspected, reads
as running. ``game_running`` is true for running and lingering alike.

What counts as the game. A process is the game when its image is a Civ4 game executable: the process name (comm), the
basename of argv[0], or the basename of argv[1] behind a wine loader, starts with ``Civ4BeyondSword``. Under
Wine/Proton /proc/<pid>/exe is the wine preloader, so the image is read from the command line only. Any other process
that names ``Civ4BeyondSword.exe`` in an argument (a launcher or wrapper) is ``lingering``, except our ancestors and
inspection tools such as pgrep or tail.

What does not count (the false positive of 2026-12-02). The loader's own Wine tests (``make test-wine``) run test
programs named ``Civ4BeyondSword.exe`` from ``build/wine/runs/<case>/``. A process whose exe path, as the command line
gives it (or, for a bare or relative name, the process's working directory joined to it; its folder is also canonicalised with realpath, and both the text and the
real location must say so, so a symlink never hides the real game), has a build or test output
directory as a path component (``build``, ``builds``, ``_build``, ``.build``, ``cmake-build-*``) that lies inside a git
checkout (an ancestor holding ``.git``) whose root has a Makefile, read on this host, is not the game, and is not
lingering either, UNLESS the path also looks like a real install: a component ``steamapps``, a component
naming "Sid Meier" or "Civilization", or (when the folder can be read on this host) a folder holding ``Assets``,
``Beyond the Sword`` or ``Civ4Launcher.exe``. The rule only ever removes a process, so it is conservative: a build directory outside such a
checkout (a real install in a plain folder named ``build``), a ``C:`` path, an ancestor that cannot be read, no path,
an unreadable working directory, a folder that exists but cannot be listed (only not-found and not-a-directory
mean "no install here"), a name that is not in a build tree and every doubt all leave the process counted as
the game. A real Steam, GOG or Heroic launch (a steamapps library, a ``Games/Heroic`` or ``GOG Games`` folder, a
Proton prefix path) never has a build component and is always detected.

Zombies are skipped unless a thread of theirs still runs. A pid that vanishes mid-scan is skipped; a pid that exists
but cannot be inspected (PermissionError) fails closed.

A passing process (2026-12-24). The reads of one process are separate calls, so a process of any program that goes
away, or whose pid is given to another, while it is read is counted: what it was cannot be told. One look does that on
a busy machine, so ``game_state`` looks again when nothing but such doubt says ``running``. Everything a look sees for
certain (a game image, a pid that cannot be inspected, a table that cannot be read, a launcher that names the exe) is
answered at once. Doubt is cleared only by two looks in a row that show no game at all (one could fall between the end
of a game's process and the start of the one it hands over to), at most ``LOOKS`` looks are made, and the same pid
doubted in two of them blocks. No flag, variable or file changes this.
"""

from __future__ import annotations

import os
import pathlib
import re
import sys
import typing

GAME_PROCESS = "civ4beyondsword"  # Civ4BeyondSword.exe; matched as the process image (comm, argv[0], a wine loader's argv[1])
# Wrappers that name the exe in an argument while launching or tearing down the game are many (reaper, pressure-vessel,
# umu, steam.exe, `wine start`, `sh -c`, gamemoderun, mangohud, env ...), so the default is inverted: ANY process with an
# argument whose basename is Civ4BeyondSword.exe is game-related (lingering), except these inspection tools.
_INSPECTORS = ("pgrep", "pkill", "grep", "egrep", "fgrep", "rg", "ugrep", "ag", "ack", "ps", "tail", "head", "less",
               "more", "cat", "bat", "sed", "awk", "gawk", "file", "strings", "stat", "ls", "find", "fd", "wc", "diff",
               "cmp", "sha256sum", "md5sum", "xxd", "hexdump", "od", "vim", "vi", "nano", "emacs", "tee", "cp", "mv", "rm",
               "ln", "svn", "git")
_WINE_LOADERS = ("wine", "wine64", "wine-preloader", "wine64-preloader", "wine-stable", "wine-development")

STATE_RUNNING, STATE_LINGERING, STATE_ABSENT = "running", "lingering", "absent"
LOOKS = 6  # the most looks one ``game_state`` call makes at the process table


class GameState(typing.NamedTuple):
    """``state`` is running (a game process exists, or /proc cannot be trusted), lingering (no game process, but a
    launcher or supervisor still names the exe: the game is starting or shutting down) or absent."""

    state: str
    pids: tuple[int, ...] = ()
    note: str = ""

    @property
    def message(self) -> str:
        if self.state == STATE_LINGERING:
            return (f"the game process is gone but its launcher is still shutting down (or starting): {self.note}. "
                    "Wait for those processes to exit, or close them from Steam/Heroic, then retry")
        return "the game is running (the owner may be playing)"


def _base(arg: str) -> str:
    return arg.replace("\\", "/").rsplit("/", 1)[-1].strip().lower()


def _stat_full(entry: pathlib.Path) -> tuple[str, int, int] | None:
    """(state letter, ppid, start time) from /proc/<pid>/stat, parsed after the LAST ')' (comm may hold ')' and
    spaces). The start time is field 22 (proc_pid_stat(5)): with the pid it names one process for good."""
    try:
        raw = (entry / "stat").read_text(errors="replace")
        rest = raw[raw.rindex(")") + 1:].split()
        return rest[0], int(rest[1]), int(rest[19])
    except (OSError, ValueError, IndexError):
        return None


def _stat(entry: pathlib.Path) -> tuple[str, int] | None:
    """(state letter, ppid) from /proc/<pid>/stat."""
    full = _stat_full(entry)
    return None if full is None else (full[0], full[1])


def _ancestors(proc_root: pathlib.Path, pid: int) -> set[int]:
    """Our own pid and its parents up to init, read from ``proc_root`` (a parent shell's command line may name the exe)."""
    seen = {pid}
    cur = pid
    for _ in range(64):
        st = _stat(proc_root / str(cur))
        if st is None or st[1] <= 0 or st[1] in seen:
            break
        seen.add(st[1])
        cur = st[1]
    return seen


_BUILD_DIRS = ("build", "builds", "_build", ".build")
_BUILD_PREFIXES = ("cmake-build-",)
_INSTALL_SENTINELS = ("assets", "beyond the sword", "civ4launcher.exe")
_ABS_RE = re.compile(r"^(?:/|[A-Za-z]:[\\/])")
_TOKEN_TAIL_RE = re.compile(r"[^\s\"'=;()<>|&`$]*$")
_EXE_RE = re.compile(r"civ4beyondsword\w*\.exe(?![\w.])", re.IGNORECASE)


def _components(path: str) -> list[str]:
    return [c for c in path.replace("\\", "/").split("/") if c]


def _looks_like_install(dirs: list[str], full: str) -> bool:
    """A real game folder: a steamapps/Sid Meier/Civilization component, or (when readable here) its usual contents."""
    for c in dirs:
        low = c.lower()
        if low == "steamapps" or "sid meier" in low or "civilization" in low:
            return True
    if full.startswith("/"):  # a Z:\ path is the host's root; C:\ lies in a prefix we cannot map, so only text counts
        host = full
    elif re.match(r"^[Zz]:[\\/]", full):
        host = full[2:].replace("\\", "/")
    else:
        return False
    try:
        names = {n.lower() for n in os.listdir(os.path.dirname(host) or "/")}
    except (FileNotFoundError, NotADirectoryError):
        return False  # certainly not on this host: no install here
    except (OSError, ValueError):
        return True  # the folder exists but cannot be read (permission denied, a loop ...): fail closed, count it
    return any(s in names for s in _INSTALL_SENTINELS)


def _exists(path: str) -> bool | None:
    """True or False when the path is there or certainly not; None when it cannot be told (fail closed)."""
    try:
        os.lstat(path)
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return None


def _in_make_checkout(parents: list[str], full: str) -> bool:
    """True only when the build directory lies inside a git checkout (an ancestor holding ``.git``) whose root holds a
    Makefile, read on this host. A Windows ``C:`` path (no host mapping), an unreadable ancestor or anything else that
    cannot be told is False, so the process is counted."""
    if full.startswith("/"):
        names = parents
    elif re.match(r"^[Zz]:[\\/]", full):
        names = parents[1:]
    else:
        return False
    here = "/" + "/".join(names)
    for _ in range(128):
        has_git = _exists(os.path.join(here, ".git"))
        if has_git is None:
            return False
        if has_git:
            found = [_exists(os.path.join(here, m)) for m in ("Makefile", "GNUmakefile", "makefile")]
            return any(f is True for f in found) and None not in found
        up = os.path.dirname(here)
        if up == here:
            return False
        here = up
    return False


def _in_build_tree(token: str, cwd: typing.Callable[[], str | None]) -> bool:
    """True only when ``token`` (an exe path as the command line gives it) is positively under a build or test
    output tree and does not look like a real install. A relative or bare name is joined to the working directory;
    when that is unknown the answer is False (the process is then counted: fail closed)."""
    full = token
    if not _ABS_RE.match(token):
        base = cwd()
        if not base:
            return False
        full = base.rstrip("/") + "/" + token.replace("\\", "/")
    if ".." in _components(full)[:-1]:  # a path that climbs out of a directory is not resolved here: count it
        return False
    if not _in_build_tree_text(full):
        return False
    real = _real_path(full)  # the host folder is judged by where it really is: a symlink must not hide the real game
    return real is not None and _in_build_tree_text(real)


def _real_path(full: str) -> str | None:
    """``full`` with its folder canonicalised (os.path.realpath) on the host; a ``Z:`` path becomes its unix path and
    a ``C:`` path (no host mapping) is returned as it is. None when it cannot be told (the process is then counted)."""
    if full.startswith("/"):
        host, prefix = full, ""
    elif re.match(r"^[Zz]:[\\/]", full):
        host, prefix = full[2:].replace("\\", "/"), full[:2]
    else:
        return full
    try:
        folder, base = os.path.split(host)
        return prefix + os.path.join(os.path.realpath(folder or "/"), base)
    except (OSError, ValueError):
        return None


def _in_build_tree_text(full: str) -> bool:
    """The build-tree test on one path text: a build component inside a make checkout and not a real-looking install."""
    dirs = _components(full)[:-1]
    if ".." in dirs:
        return False
    first = next((i for i, c in enumerate(dirs)
                  if c.lower() in _BUILD_DIRS or c.lower().startswith(_BUILD_PREFIXES)), -1)
    if first < 0 or not _in_make_checkout(dirs[:first], full):
        return False
    return not _looks_like_install(dirs, full)


def _image_arg(comm: str, argv: list[str]) -> tuple[bool, str | None]:
    """(is the game's image, the argument that names the exe or None when only comm does)."""
    if argv:
        first = _base(argv[0])
        if first.startswith(GAME_PROCESS):
            return True, argv[0]
        wine = first in _WINE_LOADERS or first.endswith("-preloader")
        if wine and len(argv) > 1 and _base(argv[1]).startswith(GAME_PROCESS):
            return True, argv[1]
    return comm.startswith(GAME_PROCESS[:14]), None


def _is_image(comm: str, argv: list[str], cwd: typing.Callable[[], str | None] = lambda: None) -> bool:
    """The game's image: comm, argv[0] or a wine loader's argv[1] names the exe, and its path is not in a build tree."""
    is_image, arg = _image_arg(comm, argv)
    return is_image and not (arg is not None and _in_build_tree(arg, cwd))


def _names_exe(argv: list[str], cwd: typing.Callable[[], str | None] = lambda: None) -> bool:
    """The exe named anywhere inside an argument (a path, `Z:Civ4BeyondSword.exe`, `--app=...`, a `sh -c` string, with
    `;`, `>`, `)` or `$(` around it), unless every such name is a path inside a build tree. `...exe.log` and a bare
    pattern without `.exe` do not match."""
    for a in argv:
        for m in _EXE_RE.finditer(a):
            tail = _TOKEN_TAIL_RE.search(a[: m.start()])
            token = (tail.group(0) if tail else "") + m.group(0)
            # A token cut at a space ("Sid Meier's Civilization IV/.../Civ4BeyondSword.exe" inside a `sh -c` string) is
            # relative with a separator in it, and joining it to the cwd would invent a path: count it.
            cut = token != a.strip() and not _ABS_RE.match(token) and ("/" in token or "\\" in token)
            if cut or not _in_build_tree(token, cwd):
                return True
    return False


def _is_inspector(comm: str, argv: list[str]) -> bool:
    return comm in _INSPECTORS or (bool(argv) and _base(argv[0]) in _INSPECTORS)


def _cwd_reader(entry: pathlib.Path, used: list[bool]) -> typing.Callable[[], str | None]:
    """A reader of /proc/<pid>/cwd, called only when an exe name has no directory of its own; None when unreadable.
    ``used`` gets a True appended on every call, so the caller knows a later read decided the verdict."""

    def read() -> str | None:
        used.append(True)
        try:
            return os.readlink(entry / "cwd")
        except OSError:
            return None

    return read


def _only_zombie_leader(entry: pathlib.Path) -> bool:
    """A zombie thread-group leader whose other threads still run is not gone: look in /proc/<pid>/task."""
    try:
        return not any(t.name != entry.name for t in (entry / "task").iterdir())
    except (FileNotFoundError, NotADirectoryError, ProcessLookupError):
        return True  # no thread list: nothing runs
    except OSError:
        return False  # exists but cannot be listed (PermissionError and the rest): not provably dead, so classify it


def _same_process(entry: pathlib.Path, start: int | None, strict: bool) -> bool:
    """True when /proc/<pid> still holds the process whose start time was read first. A pid can be recycled between
    the separate reads of one process (stat, comm, cmdline, task, cwd), and the later reads would then describe
    another process and could wrongly clear the real game. A changed start time, or none to compare, is False (the
    caller counts the process). A pid that is gone is False only when ``strict`` (a later read, the working directory
    or the zombie thread list, decided the verdict); otherwise it exited and is skipped as before."""
    now = _stat_full(entry)
    if now is None:
        try:
            gone = not entry.exists()
        except OSError:
            gone = False  # cannot even tell: doubt
        return gone and not strict and start is not None
    return start is not None and now[2] == start


def _look(proc_root: pathlib.Path) -> tuple[GameState, bool]:
    """One /proc snapshot, classified; the second value is True when a ``running`` answer rests on doubt alone (a pid
    that went away or changed hands while it was read, and no launcher beside it), which ``game_state`` looks at again.

    A game process is one whose image is the exe (comm, argv[0] basename, or argv[1] behind a wine loader, and not
    inside a build or test output tree; see the module docstring). That test
    is applied to every process except our own pid, ancestors included (the game may be our parent). Any other process
    that names ``Civ4BeyondSword.exe`` in an argument (a launcher or wrapper starting or stopping the game) is
    ``lingering``, unless it is one of our ancestors (a parent shell merely quoting the name) or an inspection tool
    such as pgrep or tail. Zombies are skipped unless a thread of theirs still runs.
    """
    try:
        entries = list(proc_root.iterdir())
    except OSError as exc:
        print(f"WARNING cannot read {proc_root} ({exc}); assuming the game may be running", file=sys.stderr)
        return GameState(STATE_RUNNING, (), "/proc unreadable"), False
    if not any(e.name.isdigit() for e in entries):  # a real /proc always lists at least our own pid
        print(f"WARNING {proc_root} shows no processes; assuming the game may be running", file=sys.stderr)
        return GameState(STATE_RUNNING, (), "/proc shows no processes"), False
    me = os.getpid()
    ancestors = _ancestors(proc_root, me)
    running: list[tuple[int, str]] = []  # seen for certain: a game image
    doubted: list[tuple[int, str]] = []  # counted because what the process was cannot be told
    lingering: list[tuple[int, str]] = []
    for entry in entries:
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        pid = int(entry.name)
        first = _stat_full(entry)  # read first, and again after the last read: see _same_process
        start = None if first is None else first[2]
        try:
            name = (entry / "comm").read_text(errors="replace").strip()
            raw = (entry / "cmdline").read_bytes()
        except (FileNotFoundError, ProcessLookupError):
            continue  # exited during the scan
        except OSError as exc:  # PermissionError and the rest: it exists but cannot be inspected
            print(f"WARNING cannot inspect pid {pid} ({exc}); assuming the game may be running", file=sys.stderr)
            return GameState(STATE_RUNNING, (pid,), f"cannot inspect pid {pid}"), False
        comm = name.lower()
        if first is not None and first[0] in ("Z", "X", "x") and _only_zombie_leader(entry):
            if _same_process(entry, start, True):
                continue
            doubted.append((pid, name))
            continue
        argv = [a.decode("latin-1") for a in raw.split(b"\0") if a]
        used: list[bool] = []
        cwd = _cwd_reader(entry, used)
        if _is_image(comm, argv, cwd):
            running.append((pid, name))
        elif pid not in ancestors and _names_exe(argv, cwd) and not _is_inspector(comm, argv):
            lingering.append((pid, comm))
        elif not _same_process(entry, start, bool(used)):
            doubted.append((pid, name))  # the pid was recycled (or its process is gone) while it was read
    counted, why = running, "it is the game's program"
    if not counted:
        counted, why = doubted, "it went away or changed hands while it was looked at, so what it was cannot be told"
    if counted:
        note = "; ".join(f"pid {p} ({c}): {why}" for p, c in counted)
        # a launcher seen beside the doubt is certain: nothing is looked at again
        return GameState(STATE_RUNNING, tuple(p for p, _ in counted), note), not running and not lingering
    if lingering:
        return GameState(STATE_LINGERING, tuple(p for p, _ in lingering),
                         ", ".join(f"{c} (pid {p})" for p, c in lingering)), False
    return GameState(STATE_ABSENT), False


def game_state(proc_root: pathlib.Path = pathlib.Path("/proc")) -> GameState:
    """Classify the game's presence from the /proc table; fails closed: unreadable /proc -> running.

    One look (:func:`_look`) decides unless it says ``running`` on doubt alone; then further looks are made, as the
    module docstring says ("A passing process"). The note of a ``running`` answer says why each pid was counted.

    Namespaces: the host's /proc lists every process of child PID namespaces (Flatpak, pressure-vessel containers),
    so a sandboxed Steam or Heroic game is visible here. If this tool itself ran inside a PID namespace (a sandbox),
    /proc would show only that namespace and a game outside it would read as absent; the tools are run on the host.
    """
    state, doubt = _look(proc_root)
    if not doubt:
        return state
    clear, doubted = 0, set(state.pids)   # every pid any look has doubted
    for _ in range(LOOKS - 1):
        look, doubt = _look(proc_root)
        if doubt:
            clear, state = 0, look
            if doubted & set(look.pids):
                break
            doubted |= set(look.pids)
        elif look.state == STATE_ABSENT:
            clear += 1
            if clear == 2:
                return look
        else:
            return look
    return state


def game_running(proc_root: pathlib.Path = pathlib.Path("/proc")) -> bool:
    """True if the game is running or its launcher is still starting it or shutting it down (fail-safe: both block).
    Use :func:`game_state` to tell the two apart for a message."""
    return game_state(proc_root).state != STATE_ABSENT

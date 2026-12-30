"""The files the pack spikes (SP-1..SP-3) place in the game folders, and the ledger that places and removes them.

A stub is `probe/CmlSpikeStub.py` with its tag and mode filled in (a throwaway map script that logs `[cmlspike] <tag> ...` lines
to PythonDbg.log); a save is the owner's save with the map-script name edited in a copy. Both go in through `Placement`, the
way every file this harness puts in a game folder goes in: the ledger is written FIRST (state `creating`, the sha256 it will
have), the file is created exclusively (never over an existing one), verified, and marked `placed`. Removal deletes a file only
while its hash still matches the ledger, plus the `.pyc` the game compiled beside a script (when none was there before), and
folders only when they were created by the ledger and are empty. A save is the owner's data: its SOURCE is only read, the copy
is what is placed, and no save ever goes into a repository.

Nothing here launches or signals a game; `Placement.place` and `.remove` refuse while one runs.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import pathlib
import re
import time
from collections.abc import Callable, Sequence

HERE = pathlib.Path(__file__).resolve().parent
TEMPLATE = HERE / "probe" / "CmlSpikeStub.py"
SAVE_EXT = ".CivBeyondSwordSave"


class PlacementStop(Exception):
    """A refusal: nothing was placed (or removed) beyond what the ledger already says."""


@dataclasses.dataclass(frozen=True)
class Layout:
    """Where the files go: the Steam and GOG game folders and documents folders, the mod."""

    steam_dir: pathlib.Path     # the install root: its PublicMaps, Warlords and Beyond the Sword folders (the exe sits in the last)
    steam_docs: pathlib.Path
    gog_dir: pathlib.Path       # the same for the GOG copy
    gog_docs: pathlib.Path
    c2c: pathlib.Path

    @property
    def steam_exe_dir(self) -> pathlib.Path:
        return self.steam_dir / "Beyond the Sword"

    @property
    def gog_exe_dir(self) -> pathlib.Path:
        return self.gog_dir / "Beyond the Sword"

    @property
    def saves(self) -> pathlib.Path:
        return self.steam_docs / "Saves" / "single"

    def folders(self, base: pathlib.Path, docs: pathlib.Path) -> dict[str, pathlib.Path]:
        return {"base": base / "PublicMaps", "warlords": base / "Warlords" / "PublicMaps",
                "bts": base / "Beyond the Sword" / "PublicMaps", "user": docs / "PublicMaps",
                "c2cpriv": self.c2c / "PrivateMaps"}


# one stub: its tag (what its log lines say), its mode (the template's MODE) and where it goes
Stub = tuple[str, str, pathlib.Path]


def scan_stubs(lay: Layout) -> list[Stub]:
    """The SP-1/SP-3 stubs of the Steam copy: an `order` stub per map folder, a `clash` stub (one module name in every folder),
    and for the BtS and the C2C private folders a raising stub, the stub that sorts after it, and a hidden-option stub."""
    out: list[Stub] = []
    for key, d in lay.folders(lay.steam_dir, lay.steam_docs).items():
        out.append((f"order-{key}", "modprobe" if key in ("bts", "c2cpriv") else "order", d / f"cmlspike_order_{key}.py"))
        out.append((f"clash-{key}", "order", d / "cmlspike_clash.py"))
    for key in ("bts", "c2cpriv"):
        d = lay.folders(lay.steam_dir, lay.steam_docs)[key]
        out.append((f"raise-{key}", "raise", d / f"cmlspike_a_raise_{key}.py"))
        out.append((f"after-raise-{key}", "order", d / f"cmlspike_b_after_{key}.py"))
        out.append((f"hidden-{key}", "hidden", d / f"cmlspike_hidden_{key}.py"))
    return out


def list_stubs(lay: Layout) -> list[Stub]:
    """Section A (`owner-steam-list`): the order, clash and hidden stubs; the raising pair belongs to section D."""
    return [s for s in scan_stubs(lay) if s[0].split("-")[0] in ("order", "clash", "hidden")]


def raise_stubs(lay: Layout) -> list[Stub]:
    """Section D (`owner-raise-bts`): the stub that raises at import and the one that sorts after it, in the BtS folder."""
    return [s for s in scan_stubs(lay) if s[0] in ("raise-bts", "after-raise-bts")]


def gog_stubs(lay: Layout) -> list[Stub]:
    """Section B (`gog-stock`): the order and clash stubs in the GOG copy's four folders, and a hidden-option stub."""
    g = lay.folders(lay.gog_dir, lay.gog_docs)
    out: list[Stub] = []
    for key in ("base", "warlords", "bts", "user"):
        out.append((f"gog-order-{key}", "modprobe" if key == "bts" else "order", g[key] / f"cmlspike_order_{key}.py"))
        out.append((f"gog-clash-{key}", "order", g[key] / "cmlspike_clash.py"))
    out.append(("gog-hidden-bts", "hidden", g["bts"] / "cmlspike_hidden_bts.py"))
    return out


def load_stubs(lay: Layout, stock: bool = False) -> list[Stub]:
    """Section C (`steam-load`): the map script the game makes the saves with (C2C's private folder), and with `stock` the one of the
    unmodded game (the BtS public folder). No save is ever edited: the game writes its own saves with these scripts. Both are `hook`
    stubs (a hidden option and load-time latitude hooks that log the option value they read), so the same saves answer the load-time
    hook questions (PACK-001 Open Question 7, PACK-002 Open Question 1)."""
    st = lay.folders(lay.steam_dir, lay.steam_docs)
    out = [("loadlog-c2c", "hook", st["c2cpriv"] / "cmlspike_loadlog.py")]
    if stock:
        out.append(("loadlog-stock", "hook", st["bts"] / "cmlspike_stocklog.py"))
    return out


def stub_bytes(tag: str, mode: str, template: pathlib.Path = TEMPLATE) -> bytes:
    return template.read_text().replace("@TAG@", tag).replace("@MODE@", mode).encode("latin-1")


@dataclasses.dataclass
class Item:
    """One file to place: what it is (for the ledger and the dry run), where it goes, and how to make its bytes."""

    what: str
    dest: pathlib.Path
    make: Callable[[], bytes]
    source: pathlib.Path | None = None


def stub_items(stubs: list[Stub], template: pathlib.Path = TEMPLATE) -> list[Item]:
    return [Item(f"stub {tag} ({mode})", dest, (lambda t=tag, m=mode: stub_bytes(t, m, template))) for tag, mode, dest in stubs]


def sha(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Placement:
    """The ledgered placement and removal. `running()` says whether a Civ4 game runs (both refuse while it does)."""

    def __init__(self, ledger_path: pathlib.Path, running: Callable[[], bool], say: Callable[[str], None] = print):
        self.path, self.running, self.say = ledger_path, running, say

    # ---- the ledger file
    def read(self) -> dict:
        if self.path.exists():
            return json.loads(self.path.read_text())
        return {"entries": [], "dirs": [], "history": []}

    def _write(self, led: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(led, indent=2))
        os.replace(tmp, self.path)

    def live(self) -> list[dict]:
        """The entries not yet removed (state `creating` or `placed`)."""
        return [e for e in self.read()["entries"] if e["state"] in ("creating", "placed")]

    # ---- place
    def check(self, items: list[Item], dirs: Sequence[pathlib.Path] = ()) -> None:
        """Refuse before anything is written: a destination that exists (or is a link), a folder that is missing, a save whose
        source cannot be read."""
        for it in items:
            parent_ok = it.dest.parent.is_dir() or it.dest.parent in dirs
            if it.dest.exists() or it.dest.is_symlink() or not parent_ok:
                raise PlacementStop(f"{it.dest} exists or its folder is missing ({it.what}); nothing placed")
            if it.source is not None and not it.source.is_file():
                raise PlacementStop(f"the source of {it.what} is not a file: {it.source} (a save is never made up); nothing placed")

    def plan(self, items: list[Item], dirs: Sequence[pathlib.Path] = ()) -> list[str]:
        """What `place` would do, one line per file action (a dry run prints them; nothing is read but sizes, nothing written)."""
        lines = [f"create folder (if absent): {d}" for d in dirs]
        for it in items:
            size = ""
            try:
                size = f", {len(it.make())} bytes"
            except (OSError, PlacementStop) as exc:
                size = f", NOT READABLE: {exc}"
            src = f" from {it.source}" if it.source else ""
            lines.append(f"place {it.what}{src}: {it.dest}{size}")
        return lines

    def place(self, set_name: str, items: list[Item], dirs: Sequence[pathlib.Path] = ()) -> list[str]:
        if self.running():
            raise PlacementStop("a Civ4 game is running; nothing placed")
        self.check(items, dirs)
        data = [(it, it.make()) for it in items]   # every byte made (and every save edit checked) before the first file is written
        led = self.read()
        led["history"].append({"t": time.time(), "op": "place", "set": set_name})
        for d in dirs:
            if not d.exists():
                led["dirs"].append({"path": str(d), "state": "creating"})
                self._write(led)
                d.mkdir()
                led["dirs"][-1]["state"] = "created"
                self._write(led)
        done = []
        for it, b in data:
            pyc = it.dest.with_suffix(".pyc")
            e = {"path": str(it.dest), "what": it.what, "set": set_name, "sha256": hashlib.sha256(b).hexdigest(), "state": "creating",
                 "pyc_before": pyc.exists()}
            led["entries"].append(e)
            self._write(led)   # the ledger first, then the file
            try:
                fd = os.open(it.dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            except FileExistsError as exc:   # it appeared after `check`: the ledger keeps `creating`, and a removal never deletes a file that is not ours
                raise PlacementStop(f"{it.dest} appeared before it could be created (not ours; left alone)") from exc
            with os.fdopen(fd, "wb") as fh:
                fh.write(b)
            if sha(it.dest) != e["sha256"]:
                raise PlacementStop(f"verify failed for {it.dest}; the ledger keeps it as `creating`")
            e["state"] = "placed"
            e["placed_at"] = time.time()
            self._write(led)
            done.append(f"placed {it.what}: {it.dest}")
        return done

    # ---- saves the game writes (the owner's game data: never copied anywhere, removed at the end by this ledger)
    def adopt_pending(self, set_name: str, path: pathlib.Path, what: str) -> None:
        """The ledger first: a save the game is about to write under this exact name. The file must not exist (a save is never
        overwritten), so what the ledger holds at the end is ours; it has no hash until it is complete."""
        if path.exists() or path.is_symlink():
            raise PlacementStop(f"{path} exists; a save is never overwritten or adopted")
        led = self.read()
        led["entries"].append({"path": str(path), "what": what, "set": set_name, "sha256": None, "state": "creating", "pyc_before": True,
                               "adopted": True})
        self._write(led)

    def adopt_done(self, path: pathlib.Path) -> None:
        led = self.read()
        for e in led["entries"]:
            if e["path"] == str(path) and e.get("adopted") and e["state"] == "creating":
                e["sha256"], e["state"], e["placed_at"] = sha(path), "placed", time.time()
        self._write(led)

    # ---- remove
    def remove(self, dry: bool = False, match: str | None = None, set_name: str | None = None) -> tuple[int, list[str]]:
        """Remove what the ledger placed (optionally only paths matching `match`). Returns (problems, lines). A file whose hash
        differs is NOT removed and counts as a problem; a `.pyc` the game compiled beside a placed script goes too. With `set_name`
        only the entries of that set (the folders the ledger holds are then left alone)."""
        if not dry and self.running():
            raise PlacementStop("a Civ4 game is running; nothing removed")
        led = self.read()
        lines: list[str] = []
        bad = 0
        verb = "would remove " if dry else "removed "
        for e in led["entries"]:
            if e["state"] not in ("creating", "placed") or (match and not re.search(match, e["path"])) or (set_name and e.get("set") != set_name):
                continue
            p = pathlib.Path(e["path"])
            pyc = p.with_suffix(".pyc")
            if p.exists() and e.get("adopted") and e["sha256"] is None:   # a save the game was writing: ours by name (it did not exist before)
                lines.append(verb + f"{p} (a save the game wrote, not complete in the ledger)")
                if not dry:
                    p.unlink()
            elif p.exists():
                if sha(p) != e["sha256"]:
                    lines.append(f"NOT REMOVED (hash differs from the ledger): {p}")
                    bad += 1
                    continue
                lines.append(verb + str(p))
                if not dry:
                    p.unlink()
            if pyc.exists() and not e["pyc_before"]:
                lines.append(verb + f"{pyc} (compiled by the game after placement)")
                if not dry:
                    pyc.unlink()
            if not dry:
                e["state"] = "removed"
                e["removed_at"] = time.time()
                self._write(led)
        for d in led["dirs"]:
            if d["state"] not in ("creating", "created") or set_name or (match and not re.search(match, d["path"])):
                continue
            p = pathlib.Path(d["path"])
            if p.is_dir() and not any(p.iterdir()):
                lines.append(("would remove folder " if dry else "removed folder ") + str(p))
                if not dry:
                    p.rmdir()
                    d["state"] = "removed"
            elif p.is_dir():
                lines.append(f"folder NOT removed (not empty): {p}")
                bad += 1
            elif not dry:
                d["state"] = "removed"
        if not dry:
            led["history"].append({"t": time.time(), "op": "remove", "problems": bad})
            self._write(led)
        return bad, lines

    def status_lines(self) -> list[str]:
        led = self.read()
        return [f"{e['state']} {e['path']}" for e in led["entries"]] + [f"dir {d['state']} {d['path']}" for d in led["dirs"]]

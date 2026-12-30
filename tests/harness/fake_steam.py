"""Test helper (not a test): fake Steam, Proton, prefix and /proc trees for the launching tools' tests.

Used by test_launch.py, test_spike.py and the other harness tests. Everything is
built under a pytest ``tmp_path``; nothing here reads or writes a real Steam, prefix or game folder.
"""

from __future__ import annotations

import pathlib

import launch

SAMPLE_INI = (
    "[DEBUG]\n"
    "loggingenabled = 1\n"
    "\n"
    "[GAME]\n"
    "QuickHandicap = HANDICAP_NOBLE\n"
    "Map = C2C_FlexibleSpace\n"
    "SeaLevel = SEALEVEL_MEDIUM\n"
    "Climate = CLIMATE_TEMPERATE\n"
    "WorldSize = WORLDSIZE_GIANT\n"
    "\n"
    "[CONFIG]\n"
    "mod = 0\n"
    "Map = not-this-one\n"  # a same-named key outside [GAME] must be left alone
)

VDF = (
    '\t"CompatToolMapping"\n\t{\n'
    '\t\t"1808500"\n\t\t{\n\t\t\t"name"\t\t"proton_11"\n\t\t}\n'
    '\t\t"8800"\n\t\t{\n\t\t\t"name"\t\t"GE-Proton11-11-x86_64"\n\t\t\t"config"\t\t""\n\t\t}\n'
    '\t}\n'
)


def mkproc(root: pathlib.Path, pid: int, comm: str, maps: str = "", cmdline: str | None = None,
           ppid: int = 1, sid: int | None = None) -> None:
    """One fake /proc/<pid> with comm, maps, cmdline (NUL-separated) and a stat line carrying ppid and session."""
    d = root / str(pid)
    d.mkdir()
    (d / "comm").write_text(comm + "\n")
    (d / "maps").write_text(maps)
    (d / "cmdline").write_bytes((cmdline if cmdline is not None else comm).replace(" ", "\0").encode() + b"\0")
    (d / "stat").write_text(f"{pid} ({comm}) S {ppid} {pid} {sid if sid is not None else pid} 0 -1 4194560 0 0\n")


def exe_maps(path: str = "/games/Beyond the Sword/Civ4BeyondSword.exe") -> str:
    """A maps line that maps the game exe at `path`."""
    return f"00400000-00c15000 r-xp 00000000 08:01 1234 {path}\n"


def tool(path: pathlib.Path, require: str | None = None) -> None:
    """Write a toolmanifest.vdf in dir `path`, optionally requiring an appid."""
    path.mkdir(parents=True, exist_ok=True)
    body = '"manifest"\n{\n\t"version" "2"\n'
    if require is not None:
        body += f'\t"require_tool_appid" "{require}"\n'
    body += "}\n"
    (path / "toolmanifest.vdf").write_text(body)


def library_app(lib: pathlib.Path, appid: str, installdir: str) -> pathlib.Path:
    """Register an app in `lib` with an appmanifest and a runtime entry point; return its dir."""
    (lib / "steamapps").mkdir(parents=True, exist_ok=True)
    (lib / "steamapps" / f"appmanifest_{appid}.acf").write_text(
        f'"AppState"\n{{\n\t"appid" "{appid}"\n\t"installdir" "{installdir}"\n}}\n')
    d = lib / "steamapps" / "common" / installdir
    d.mkdir(parents=True, exist_ok=True)
    (d / "_v2-entry-point").write_text("#!/bin/sh\n")
    return d


def libraryfolders(steam_root: pathlib.Path, *libs: pathlib.Path) -> None:
    (steam_root / "steamapps").mkdir(parents=True, exist_ok=True)
    body = '"libraryfolders"\n{\n'
    for i, lib in enumerate((steam_root, *libs)):
        body += f'\t"{i}"\n\t{{\n\t\t"path"\t\t"{lib}"\n\t}}\n'
    body += "}\n"
    (steam_root / "steamapps" / "libraryfolders.vdf").write_text(body)


def fake_mod(tmp_path: pathlib.Path) -> pathlib.Path:
    mod = tmp_path / "C2C"
    (mod / "PrivateMaps").mkdir(parents=True)
    (mod / "PrivateMaps" / "C2C_FlexibleSpace.py").write_text("x")
    return mod


def game_dir(tmp_path: pathlib.Path) -> pathlib.Path:
    """The fake game folder (the folder of Civ4BeyondSword.exe) inside app 8800's installdir."""
    return tmp_path / "steamapps" / "common" / "BtS" / "Beyond the Sword"


def layout(tmp_path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path, pathlib.Path, pathlib.Path]:
    """A minimal fake install: exe; a proton whose toolmanifest requires a runtime that lives in a SECOND library
    (auto-resolved); compatdata with ini and Logs; and a mod. Returns (exe, proton, compatdata, ini, mod)."""
    exe = game_dir(tmp_path) / "Civ4BeyondSword.exe"
    library_app(tmp_path, "8800", "BtS")  # the game is installed app 8800 of the first library
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("MZ")
    proton = tmp_path / "ge" / "proton"
    tool(proton.parent, require="4183110")
    proton.write_text("#!/bin/sh\n")
    lib2 = tmp_path / "lib2"
    libraryfolders(tmp_path, lib2)  # steam_root == tmp_path, second library lib2
    runtime = library_app(lib2, "4183110", "SteamLinuxRuntime_4")
    tool(runtime)
    compat = tmp_path / "compatdata" / "8800"
    docs = compat / launch.DOCS_REL
    (docs / "Logs").mkdir(parents=True)
    (docs / "Saves" / "single").mkdir(parents=True)
    ini = docs / "CivilizationIV.ini"
    ini.write_text(SAMPLE_INI)
    mod = fake_mod(tmp_path)
    return exe, proton, compat, ini, mod

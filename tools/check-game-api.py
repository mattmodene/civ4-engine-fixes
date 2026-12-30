#!/usr/bin/env python3
"""Hold the list of the game's Python names that our scripts use to the source of a Caveman2Cosmos checkout.

    python3 -I -B tools/check-game-api.py --c2c CHECKOUT [--rev REVISION] [--list FILE]

The list (``tests/harness/game-api.txt``, its form is in its header) is what the offline tests hold every script sent to the game to
(``tests/harness/test_game_api.py``); this tool shows that the list itself is true. It reads the checkout's committed files at REVISION (default
HEAD), never the working tree, which may hold local edits, and writes nothing. For a name of the mod's DLL it asks that the class registers it,
in every file that registers the class, with the number of arguments the C++ declaration has and, for a returned object, its class. The classes
marked ``engine`` belong to the game's executable, which has no source: for those it only asks that the mod's own Python uses the name, which is
weaker and is said so, or that the list marks it as seen ``live``, which this tool cannot check. Not part of ``make check``: it needs the checkout. Exit 0: all hold, 1: the misses are listed, 2: usage or an unreadable
checkout.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tests" / "harness"))
import game_api  # noqa: E402

CLASS = re.compile(r'class_\s*<\s*(\w+)\s*(?:,\s*(?:\w+::)*bases\s*<\s*(\w+)\s*>)?[^;"]*?>\s*(?:\w+\s*)?\(\s*"(\w+)"')
LOADER = re.compile(r"class_\s*<\s*(\w+)\s*>\s*&\s*\w+\s*\)\s*\{")          # a function that fills the class it is handed
ENUM = re.compile(r'enum_\s*<\s*\w+\s*>\s*\(\s*"(\w+)"')
DEF = re.compile(r'\.\s*def(?:_readonly|_readwrite)?\s*\(\s*"(\w+)"\s*,\s*&\s*(\w+)\s*::\s*(\w+)')
OVERLOADED = re.compile(r"_overloads\s*\(")      # Boost.Python takes the default arguments of the C++ only where the registration says so
VALUE = re.compile(r'\.\s*value\s*\(\s*"(\w+)"')


class Unreadable(Exception):
    """The checkout cannot be read as a source of the mod's DLL."""


def git(repo: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False)
    if done.returncode != 0 and not (args[0] == "grep" and done.returncode == 1):   # 1 of a grep: nothing found
        raise Unreadable(f"git {args[0]} failed in the checkout: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout.decode("latin-1")


def no_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", " ", re.sub(r"//[^\n]*", "", text), flags=re.S)


class Source:
    """What the checkout's DLL registers: ``classes[name]`` is one {method: (C++ class, C++ name, takes defaults)} per file."""

    def __init__(self, repo: pathlib.Path, rev: str) -> None:
        self.repo, self.rev = repo, rev
        self.classes: dict[str, list[dict[str, tuple[str, str, bool]]]] = {}
        self.bases: dict[str, str] = {}
        self.enums: dict[str, set[str]] = {}
        self._headers: dict[str, str] = {}
        files = git(repo, "grep", "-lE", r"class_ *<|enum_ *<", rev, "--", "Sources/*.cpp").split()
        if not files:
            raise Unreadable("the checkout has no source that registers Python classes")
        for name in files:
            self._read(no_comments(git(repo, "show", name)))

    def _read(self, text: str) -> None:
        marks: list[tuple[int, str, re.Match[str] | None]] = [(m.start(), "class", m) for m in CLASS.finditer(text)]
        marks += [(m.start(), "loader", m) for m in LOADER.finditer(text)] + [(m.start(), "enum", m) for m in ENUM.finditer(text)]
        marks = [*sorted(marks, key=lambda t: t[0]), (len(text), "end", None)]
        here: dict[str, dict[str, tuple[str, str, bool]]] = {}
        for (start, kind, m), (end, _kind, _m) in zip(marks, marks[1:], strict=False):
            assert m is not None
            part = text[start:end]
            if kind == "enum":
                self.enums.setdefault(m[1], set()).update(VALUE.findall(part))
                continue
            name = m[3] if kind == "class" else m[1]
            if kind == "class" and m[2]:
                self.bases[name] = m[2]
            here.setdefault(name, {}).update(
                {d[1]: (d[2], d[3], bool(OVERLOADED.search(re.split(r"\.\s*def", part[d.end():], maxsplit=1)[0]))) for d in DEF.finditer(part)})
        for name, methods in here.items():
            if methods:
                self.classes.setdefault(name, []).append(methods)

    def header(self, cls: str) -> str:
        """The header that defines the C++ class."""
        if cls not in self._headers:
            files = git(self.repo, "grep", "-lE", rf"^\s*class\s+(\w+\s+)?{cls}\b[^;]*$", self.rev, "--", "Sources/*.h").split()
            self._headers[cls] = "\n".join(no_comments(git(self.repo, "show", f)) for f in files)
        return self._headers[cls]

    def declared(self, cls: str, method: str, defaults: bool = False) -> list[tuple[tuple[int, int], str]]:
        """((the fewest arguments, the most), the return type's text) of each declaration of the method."""
        found = []
        for m in re.finditer(rf"([\w:<>][\w:<> \t*&]*?[\s*&]){method}\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)", self.header(cls)):
            args = m[2].strip()
            most = 0 if args in ("", "void") else args.count(",") + 1
            found.append(((most - args.count("=") if defaults else most, most), m[1].strip()))
        return found

    def problem(self, cls: str, name: str, entry: game_api.Entry) -> str | None:
        while not any(name in f for f in self.classes.get(cls, [])):
            if cls not in self.bases:
                return "the class does not register it" if cls in self.classes else "no such class is registered"
            cls = self.bases[cls]
        if not all(name in f for f in self.classes[cls]):
            return "one of the files that register the class does not have it"
        for impl in {f[name] for f in self.classes[cls]}:
            forms = self.declared(*impl)
            if not forms:
                return f"the declaration of {impl[0]}::{impl[1]} was not found"
            if entry.args not in [n for n, _r in forms]:
                return (f"it takes {' or '.join(sorted({game_api.span_text(n) for n, _r in forms}))} argument(s), the list says "
                        f"{game_api.span_text(entry.args)}")
            text, want = forms[0][1], entry.returns
            if isinstance(want, tuple):
                right = "tuple" in text
            elif want == game_api.PLAIN:
                right = "tuple" not in text and not re.match(r"(const\s+)?C[yv]\w+\s*[*&]", text)
            else:
                right = re.search(rf"\b{want}\b", text) is not None
            if not right:
                return f"it returns {text}, the list says {want}"
        return None


def misses(names: game_api.Names, repo: pathlib.Path, rev: str) -> tuple[list[str], int, int]:
    """(the entries the checkout does not bear out, how many names of the DLL held, how many of the engine the mod's Python uses)."""
    source = Source(repo, rev)
    bad, held, engine = [], 0, 0
    for cls, entries in names.classes.items():
        for name, entry in entries.items():
            if cls in names.engine:
                if git(repo, "grep", "-lE", rf"\.{name}\b", rev, "--", "Assets/Python"):
                    engine += 1
                elif f"{cls}.{name}" not in names.live:
                    bad.append(f"{cls}.{name}: the mod's own Python never uses it (an engine class: no source says that it exists)")
            elif why := source.problem(cls, name, entry):
                bad.append(f"{cls}.{name}: {why}")
            else:
                held += 1
    for enum, values in names.enums.items():
        for value in sorted(values):
            if value in source.enums.get(enum, set()):
                held += 1
            elif enum in names.engine and git(repo, "grep", "-lE", rf"\b{enum}\.{value}\b", rev, "--", "Assets/Python"):
                engine += 1
            else:
                bad.append(f"{enum}.{value}: not a registered value")
    return bad, held, engine


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="hold the list of game names our scripts use to a Caveman2Cosmos checkout")
    ap.add_argument("--c2c", required=True, type=pathlib.Path)
    ap.add_argument("--rev", default="HEAD")
    ap.add_argument("--list", type=pathlib.Path, default=game_api.LIST)
    args = ap.parse_args(argv)
    try:
        names = game_api.Names(args.list.read_text(encoding="ascii"))
        bad, held, engine = misses(names, args.c2c, args.rev)
        revision = git(args.c2c, "rev-parse", args.rev).strip()
    except (Unreadable, OSError, ValueError) as exc:
        print(f"check-game-api: {exc}", file=sys.stderr)
        return 2
    print(f"check-game-api: revision {revision}: {held} names registered by the DLL, {engine} engine names used by the mod's own Python, "
          f"{len(names.live)} marked as seen live only, {len(bad)} not borne out")
    for line in bad:
        print("  " + line)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

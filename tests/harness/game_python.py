"""A stand-in for the way the game's Python 2.4 imports, for running the wrapper map script as the game would.

What it does as the game does, and how each point is known:

* A map script's ``__file__`` is ``assets/<name>.py``, which is not its place. A map script that raises is logged (``PythonErr.log``: the
  traceback, then ``Failed to load python module <name>.``) and the game goes on. A name that cannot be imported is logged as ``load_module
  <name>``, then ``<name> import failed``. [observed: the game's Python logs, Steam]
* The game's import hook takes every name. A name it has no script for is imported once more, under the same full name, with the last entry
  of ``sys.meta_path`` taken off meanwhile, whichever that is; if that fails, the hook gives nothing. [binary: exe-gog-4a0c27e6, 2026-12-22;
  the import hook is plain text in the file]
* Inside a module with a dotted ``__name__`` an import is looked for in that package first. While the package is not loaded, nothing else is
  looked at: ``import os`` is ``No module named os``. [observed: the same logs, and the game's ``python24.dll`` run by itself, 2026-12-22]

The hook here is this repository's own code for that behaviour. The code runs under Python 3 with its own ``__import__``, ``sys`` and ``open``; ``Z:`` is the host's root.
"""

from __future__ import annotations

import builtins
import importlib
import pathlib
import sys
import traceback
import types

GameIOError = type("IOError", (OSError,), {"__module__": "builtins"})       # Python 2.4's own class and wording: no file name in it
LIBRARY = ("os", "time", "math", "re")         # what a script here may import; not ``json``, which 2.4 lacks


class GameHook:
    def __init__(self, game: GamePython) -> None:
        self.game = game

    def find_module(self, _fullname, _path=None):
        return self

    def load_module(self, fullname: str):
        game = self.game
        game.say(f"load_module {fullname}")
        if fullname in game.sys.modules:
            return game.sys.modules[fullname]
        if fullname in game.scripts:
            module = types.ModuleType(fullname)
            module.__file__ = f"assets/{fullname}.py"
            game.sys.modules[fullname] = module
            game.execute(game.scripts[fullname].read_text(), fullname, module)
            return module
        taken_off = game.sys.meta_path.pop()          # the last entry, which is another's when one was appended after the game's
        try:
            game.import_(fullname)
            return game.sys.modules[fullname]
        except ImportError:
            game.say(f"{fullname} import failed")
            return None
        finally:
            game.sys.meta_path.append(taken_off)


class GamePython:
    """``maps``: the folder of the scripts the game knows by name. ``out`` and ``err`` hold what goes to its two Python logs."""

    def __init__(self, maps: pathlib.Path) -> None:
        self.scripts = {p.stem: p for p in maps.glob("*.py")}
        self.out: list[str] = []
        self.err: list[str] = []
        self.sys = types.ModuleType("sys")
        self.sys.modules = {"sys": self.sys, "os": importlib.import_module("os"), "imp": types.SimpleNamespace(load_source=self.load_source)}
        self.sys.path = []
        self.sys.meta_path = [GameHook(self)]
        self.sys.exc_info = sys.exc_info
        self.builtins = {**vars(builtins), "__import__": self.import_, "open": self.open, "print": lambda *a: self.say(" ".join(map(str, a)))}

    def say(self, text: str) -> None:
        self.out.append(text)

    @staticmethod
    def open(path, *more):
        try:
            return open(path[2:].replace("\\", "/") if path.startswith("Z:\\") else path, *more)
        except OSError as exc:
            raise GameIOError(exc.errno, exc.strerror) from None

    def load_source(self, name: str, path: str) -> types.ModuleType:
        """``imp.load_source``."""
        with self.open(path) as fh:
            source = fh.read()
        module = self.sys.modules[name] = types.ModuleType(name)
        self.execute(source, path, module)
        return module

    def execute(self, source: str, path: str, module: types.ModuleType) -> None:
        module.__dict__["__builtins__"] = self.builtins
        exec(compile(source, "<game>", "exec"), module.__dict__)      # the name py24_calls watches

    def start(self, name: str) -> types.ModuleType | None:
        """The engine's own import of a map script."""
        try:
            return self.import_(name)
        except Exception:
            self.err += [*traceback.format_exc().splitlines(), f"Failed to load python module {name}."]
            return None

    def import_(self, name, where=None, _locals=None, fromlist=(), _level=0):
        inside = (where or {}).get("__name__") or ""
        package = inside if "__path__" in (where or {}) else inside.rpartition(".")[0]
        head, *rest = name.split(".")
        parent = self.sys.modules.get(package) if package else None
        full = f"{package}.{head}" if package else head
        module = self.submodule(parent, head, full)
        if module is None and parent is not None:
            full, module = head, self.submodule(None, head, head)
        if module is None:
            raise ImportError(f"No module named {head}")
        first = module
        for part in rest:
            full += "." + part
            module = self.submodule(module, part, full)
            if module is None:
                raise ImportError(f"No module named {part}")
        if not fromlist:
            return first
        if hasattr(module, "__path__"):
            for part in fromlist:
                if not hasattr(module, part):
                    self.submodule(module, part, f"{full}.{part}")
        return module

    def submodule(self, parent, name: str, full: str):
        if full in self.sys.modules:
            return self.sys.modules[full]
        if parent is not None and not hasattr(parent, "__path__"):
            return None
        path = None if parent is None else parent.__path__
        for hook in list(self.sys.meta_path):
            loader = hook.find_module(full, path)
            if loader is not None:
                module = loader.load_module(full)
                break
        else:
            module = self.from_folders(self.sys.path if path is None else path, name, full, path is None)
        if module is not None and parent is not None:
            setattr(parent, name, module)
        return module

    def from_folders(self, folders, name: str, full: str, top: bool):
        for folder in map(pathlib.Path, folders):
            for path, package in ((folder / name / "__init__.py", True), (folder / f"{name}.py", False)):
                if path.is_file():
                    module = types.ModuleType(full)
                    module.__file__ = str(path)
                    if package:
                        module.__path__ = [str(path.parent)]
                    self.sys.modules[full] = module
                    self.execute(path.read_text(), str(path), module)
                    return module
        if top and name in LIBRARY:
            self.sys.modules[full] = importlib.import_module(name)
            return self.sys.modules[full]
        return None

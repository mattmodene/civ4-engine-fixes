"""Map-script wrapper: a run-scoped map script that delegates to another map script, pins its size and option defaults, and can bring it a census.

The harness places a copy of this file into the installed mod's PrivateMaps folder for one launch (``civ4-test new-game``,
``harness/mapscript_wrapper.py``), through its placement ledger, and removes it after. The copy has the settings below filled
in; this source leaves them empty and does nothing useful on its own.

    TARGET           the map script delegated to, by name (its module name, no ".py")
    TARGET_PATH      its file as an absolute path the game can open: used only when the game's importer does not know the name
    GRID_CELLS       None, or (width, height) in grid cells of 4 plots: the answer of getGridSize for every world size
    OPTION_DEFAULTS  {option index: value index}: the answer of getCustomMapOptionDefault for those options
    CENSUS_ENV       {variable: text, or None to unset it}: set in the game's own environment before the target is loaded
    CENSUS_MODULE    the full module name the target imports its census from (``civ4-test map-census``)
    CENSUS_SOURCE    that module's source, which a staged map-script pack never carries

How it delegates. The target is imported by its name (the harness writes the import statement into _import_target), through the game's
own importer: the same way the game imports a map script. If that fails it is loaded from TARGET_PATH under the same name. Nothing is
derived from __file__: the game gives a map script "assets/<name>.py", which is not where the script is. Every public callable of the
target is then bound here under the same name, so the game finds here exactly the functions the target defines (a function the target
does not define is not defined here either, and the game uses its own default). Only getGridSize (when GRID_CELLS is set) and getCustomMapOptionDefault (when OPTION_DEFAULTS is not
empty) are this file's own. The target's functions run in the target's own module, with its own globals. Nothing of the target is
copied into this file.

The census. The game's launcher hands no environment variable on, so the copy sets them itself, at its import: before any function of
the target runs. The module is made from CENSUS_SOURCE, and an import hook answers with it when CENSUS_MODULE is imported; no second
file is placed. Its __name__ has no dot: inside a module with a dotted name Python 2.4 looks for every import in that package first,
and while the package is not loaded it looks nowhere else, so even "import os" fails. A census that cannot be made is logged as an
ERROR and the map is generated without it.

Python 2.4 syntax (also valid Python 3, so the harness tests can run it). Every line it writes to PythonDbg.log starts with
"[CefNewGame]"; a failure's line goes on with "ERROR:".
"""

import os
import sys

TARGET = ""
TARGET_PATH = ""
GRID_CELLS = None
OPTION_DEFAULTS = {}
CENSUS_ENV = {}
CENSUS_MODULE = ""
CENSUS_SOURCE = ""

PREFIX = "[CefNewGame] "
PINNED = ["getGridSize", "getCustomMapOptionDefault"]


def _say(text):
    print(PREFIX + text)


def _reason():
    info = sys.exc_info()
    return "%s: %s" % (getattr(info[0], "__name__", info[0]), info[1])


def _make_module(name, source, path):
    """A module of that name from source text. (imp.load_source would leave a compiled file beside the mod's script.)"""
    module = type(sys)(name)
    module.__file__ = path
    eval(compile(source, path, "exec"), module.__dict__)
    return module


def _import_target():
    pass  # import TARGET


def _find_target():
    """(the target's module, how it was found)."""
    if not TARGET:
        raise ImportError("this wrapper names no target map script")
    try:
        _import_target()
        module = sys.modules.get(TARGET)
        if module is not None:
            return module, "imported by name"
        why = "no module of that name"
    except ImportError:
        why = _reason()
    _say("target %s: not importable by name (%s); trying %s" % (TARGET, why, TARGET_PATH))
    handle = open(TARGET_PATH)
    try:
        source = handle.read() + "\n"
    finally:
        handle.close()
    module = _make_module(TARGET, source, TARGET_PATH)
    sys.modules[TARGET] = module
    return module, "loaded by path"


def _load_target():
    how = "NOT LOADED"
    try:
        try:
            module, how = _find_target()
            return module
        except Exception:
            _say("ERROR: the target %s could not be loaded: %s" % (TARGET, _reason()))
            raise
    finally:
        _say("target %s: %s; __name__ %r, __file__ %r, working directory %r"
             % (TARGET, how, __name__, globals().get("__file__"), os.getcwd()))


class _CensusHook:
    """An import hook for the one name CENSUS_MODULE. An import through it also sets the package's own attribute, which an entry in
    sys.modules alone would not."""

    def __init__(self, module):
        self.module = module

    def find_module(self, fullname, path=None):
        if fullname == CENSUS_MODULE:
            return self
        return None

    def load_module(self, fullname):
        sys.modules[fullname] = self.module
        return self.module


def _install_census():
    """The run's variables and the census module, before the target is loaded. Never raises."""
    try:
        for name, value in CENSUS_ENV.items():
            if value is not None:
                os.environ[name] = value
            elif name in os.environ:
                del os.environ[name]
        if CENSUS_MODULE:
            module = _make_module("cef_census", CENSUS_SOURCE, CENSUS_MODULE + ".py")
            # First, not last: the game's own hook takes every name, and takes the last entry off while it retries one.
            # Binary-derived: Civ4BeyondSword.exe, exe-gog-4a0c27e6, 2026-12-22 (the import hook is plain text in the file).
            sys.meta_path.insert(0, _CensusHook(module))
            _say("census module %s ready" % CENSUS_MODULE)
    except Exception:
        _say("ERROR: the census could not be installed: %s" % _reason())


_install_census()
_target = _load_target()

_bound = []
for _name in dir(_target):
    if _name[:1] == "_" or _name in PINNED:
        continue
    _value = getattr(_target, _name)
    if callable(_value):
        globals()[_name] = _value
        _bound.append(_name)
_say("bound %d names of %s" % (len(_bound), TARGET))


if GRID_CELLS is not None:
    def getGridSize(argsList):
        """The pinned grid, in cells of 4 plots, for every world size; (-1,) asks on a load, and the save's size is kept."""
        if argsList and argsList[0] == -1:
            return []
        _say("getGridSize %r -> %r" % (argsList, GRID_CELLS))
        return GRID_CELLS
elif hasattr(_target, "getGridSize"):
    getGridSize = _target.getGridSize


if OPTION_DEFAULTS:
    _target_default = getattr(_target, "getCustomMapOptionDefault", None)

    def getCustomMapOptionDefault(argsList):
        """The pinned default of an option the run named; the target's own default for the others."""
        option = argsList[0]
        if option in OPTION_DEFAULTS:
            _say("getCustomMapOptionDefault %d -> %d" % (option, OPTION_DEFAULTS[option]))
            return OPTION_DEFAULTS[option]
        if _target_default is not None:
            return _target_default(argsList)
        return 0
elif hasattr(_target, "getCustomMapOptionDefault"):
    getCustomMapOptionDefault = _target.getCustomMapOptionDefault

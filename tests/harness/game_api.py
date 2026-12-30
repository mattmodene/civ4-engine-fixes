"""The game's Python names that scripts sent to the game may use (``game-api.txt``), and a reader that holds a script to them.

``problems`` follows the types through a script (``gc.getPlayer(p)`` is a CyPlayer, so ``.getCity`` must be one of its methods, with the listed
number of arguments) and reports every name it cannot place: an unknown method, function, constant or argument count, and an object whose class
it cannot tell. It follows a name through branches, loops and lists, and where two classes meet it reports the use, not a guess. What it cannot
read is reported too: a keyword or starred argument to the game, a name computed for ``getattr``, code in a string (``eval``, ``exec``), another
module's functions, a built-in or a method of Python's own that Python 2.4 does not have. It does not follow a class into or out of a function of
the script: a parameter has no class, so a game method asked of one is reported. These get past it unreported: ``global`` in a
function, a list filled by ``extend``, ``+=``, item assignment or an append through a second name, what a ``break`` skips, and a class held
only inside a ``try``. It runs nothing. ``strict`` holds a fake to the same list, so that a fake cannot answer to a name the game does not have.
``tools/check-game-api.py`` holds the list itself to the mod's source.
"""

from __future__ import annotations

import ast
import dataclasses
import functools
import inspect
import pathlib
import re
from typing import Any

LIST = pathlib.Path(__file__).resolve().parent / "game-api.txt"
PLAIN = "-"   # a number, a string, a list of them: whatever Python itself knows
NOTHING = "None"
# Python 2.4's own, written out: this file is read by a newer Python, whose names the game does not have.
PLAIN_ATTRS = set("""capitalize center count decode encode endswith expandtabs find index isalnum isalpha isdigit islower isspace istitle isupper
    join ljust lower lstrip replace rfind rindex rjust rsplit rstrip split splitlines startswith strip swapcase title translate upper zfill
    append extend insert pop remove reverse sort clear copy fromkeys get has_key items iteritems iterkeys itervalues keys popitem setdefault update
    values add discard close flush read readline readlines seek tell write writelines""".split())
PYTHON_24 = set("""False None True NotImplemented Ellipsis __debug__ __doc__ __file__ __import__ __name__ abs apply basestring bool buffer callable
    chr classmethod cmp coerce compile complex delattr dict dir divmod enumerate eval execfile file filter float frozenset getattr globals hasattr
    hash hex id input int intern isinstance issubclass iter len list locals long map max min object oct open ord pow print property range raw_input
    reduce reload repr reversed round set setattr slice sorted staticmethod str sum super tuple type unichr unicode vars xrange zip
    ArithmeticError AssertionError AttributeError EOFError EnvironmentError Exception FloatingPointError IOError ImportError IndentationError
    IndexError KeyError KeyboardInterrupt LookupError MemoryError NameError NotImplementedError OSError OverflowError ReferenceError RuntimeError
    StandardError StopIteration SyntaxError SystemError SystemExit TypeError UnboundLocalError UnicodeDecodeError UnicodeEncodeError UnicodeError
    ValueError Warning WindowsError ZeroDivisionError""".split())
MODULES = {"math", "os", "sys", "time"}   # Python's own that a script may ask anything of; the game's other modules are not on the list


ARGS = re.compile(r"\d+(-\d+)?")


def _span(text: str) -> tuple[int, int]:
    low, _dash, high = text.partition("-")
    return int(low), int(high or low)


def span_text(args: tuple[int, int]) -> str:
    return str(args[0]) if args[0] == args[1] else f"{args[0]}-{args[1]}"


@dataclasses.dataclass(frozen=True)
class Entry:
    args: tuple[int, int]   # the fewest and the most
    returns: Any   # a class name, a tuple of them (a tuple is returned), or PLAIN


class Names:
    def __init__(self, text: str) -> None:
        self.classes: dict[str, dict[str, Entry]] = {}
        self.enums: dict[str, set[str]] = {}
        self.engine: set[str] = set()
        self.live: set[str] = set()              # CLASS.METHOD of the engine's that only a live run has shown
        self.functions: dict[str, tuple[int, int]] = {}      # what the console binds beside the game's own names: name -> arguments
        self.modules: dict[str, dict[str, tuple[int, int]]] = {}   # a mod's or package's own module: function -> arguments
        for number, raw in enumerate(text.splitlines(), 1):
            words = raw.split("#", 1)[0].split()
            if not words:
                continue
            kind, rest = words[0], words[1:]
            if kind == "engine" and rest:
                self.engine.update(rest)
            elif kind == "live" and rest:
                self.live.update(rest)
            elif kind == "function" and len(rest) == 2 and ARGS.fullmatch(rest[1]):
                self.functions[rest[0]] = _span(rest[1])
            elif kind == "module" and len(rest) == 3 and ARGS.fullmatch(rest[2]):
                self.modules.setdefault(rest[0], {})[rest[1]] = _span(rest[2])
            elif kind == "enum" and len(rest) > 1:
                self.enums.setdefault(rest[0], set()).update(rest[1:])
            elif len(rest) in (2, 3) and ARGS.fullmatch(rest[1]):
                returns = rest[2] if len(rest) == 3 else PLAIN
                self.classes.setdefault(kind, {})[rest[0]] = Entry(_span(rest[1]), tuple(returns.split(",")) if "," in returns else returns)
            else:
                raise ValueError(f"line {number}: not an entry: {raw!r}")


def names() -> Names:
    return Names(LIST.read_text(encoding="ascii"))


@dataclasses.dataclass(frozen=True)
class Listed:
    """A list (or another iterable) of ``of``."""

    of: Any


@dataclasses.dataclass(frozen=True)
class Known:
    """Not a value of the game: an ``enum``, a ``class`` to construct, a ``module``, a bound ``method``, a console or ``local`` ``function``."""

    kind: str
    name: str
    entry: Entry | None = None


def merged(a: Any, b: Any) -> Any:
    """What a name is when it is ``a`` on one way through the script and ``b`` on another."""
    if a == b or b == NOTHING:
        return a
    if a == NOTHING:
        return b
    if isinstance(a, Listed) and isinstance(b, Listed):
        return Listed(merged(a.of, b.of))
    if isinstance(a, tuple) and isinstance(b, tuple) and len(a) == len(b):
        return tuple(merged(x, y) for x, y in zip(a, b, strict=True))
    return Known("mixed", " or ".join(sorted({*told(a), *told(b)})))


def told(kind: Any) -> list[str]:
    if isinstance(kind, Known):
        return kind.name.split(" or ") if kind.kind == "mixed" else [kind.name]
    return ["a plain value" if kind == PLAIN else kind if isinstance(kind, str) else "a list"]


class _Reader(ast.NodeVisitor):
    def __init__(self, api: Names, bound: dict[str, Any], later: dict[str, Any]) -> None:
        self.api = api
        self.found: list[str] = []
        self.later = later       # what the whole script has bound at its end: a function's body may use it
        self.env: dict[str, Any] = {"gc": "CyGlobalContext", "game": "CyGame", **bound}

    def twice(self, body: Any) -> None:
        """Read a loop's body as often as it takes for what it binds late to count at its top; the last reading is the one that reports."""
        before, found = dict(self.env), list(self.found)
        for _ in range(2):
            body()
            self.join(before, self.env)
            self.found = list(found)
        body()
        self.join(before, self.env)

    def join(self, *ways: dict[str, Any]) -> None:
        env = dict(ways[0])
        for way in ways[1:]:
            for name, kind in way.items():
                env[name] = merged(env[name], kind) if name in env else kind
        self.env = env

    def miss(self, node: Any, text: str) -> None:
        self.found.append(f"line {node.lineno}: {text}")

    # ---- the type of an expression
    def of(self, node: Any) -> Any:
        method = getattr(self, "of_" + type(node).__name__, None)
        if method is not None:
            return method(node)
        for child in ast.iter_child_nodes(node):
            self.of(child) if isinstance(child, ast.expr) else self.visit(child)
        return PLAIN

    def name(self, node: Any, name: str) -> Any:
        api = self.api
        if name in api.enums:
            return Known("enum", name)
        if name in api.classes:
            return Known("class", name)
        if name in api.functions:
            return Known("function", name, Entry(api.functions[name], PLAIN))
        self.miss(node, f"the name {name} is not on the list")
        return PLAIN

    def of_Name(self, node: ast.Name) -> Any:
        if node.id in self.env:
            return self.env[node.id]
        return PLAIN if node.id in PYTHON_24 else self.name(node, node.id)

    def attribute(self, node: Any, owner: Any, attr: str) -> Any:
        if isinstance(owner, Known):
            if owner.kind == "module":
                if owner.name == "CvPythonExtensions":
                    return self.name(node, attr)
                if attr in self.api.modules.get(owner.name, {}):
                    return Known("method", f"{owner.name}.{attr}", Entry(self.api.modules[owner.name][attr], PLAIN))
                if owner.name.split(".")[0] not in MODULES:
                    self.miss(node, f"{owner.name}.{attr}: {owner.name} is not a module the list knows")
                return Known("module", f"{owner.name}.{attr}")
            if owner.kind == "mixed":
                self.miss(node, f".{attr}: what it is asked of is {owner.name}")
                return PLAIN
            if owner.kind != "enum":
                self.miss(node, f"{owner.name}.{attr}: {owner.name} is not an object")
            elif attr not in self.api.enums[owner.name]:
                self.miss(node, f"{owner.name}.{attr} is not on the list")
            return PLAIN
        if isinstance(owner, str) and owner not in (PLAIN, NOTHING):
            entry = self.api.classes.get(owner, {}).get(attr)
            if entry is None:
                self.miss(node, f"{owner}.{attr} is not on the list")
                return PLAIN
            return Known("method", f"{owner}.{attr}", entry)
        if attr not in PLAIN_ATTRS:
            self.miss(node, f".{attr}: the class of what it is asked of cannot be told")
        return PLAIN

    def of_Attribute(self, node: ast.Attribute) -> Any:
        return self.attribute(node, self.of(node.value), node.attr)

    def of_Constant(self, node: ast.Constant) -> Any:
        return NOTHING if node.value is None else PLAIN

    def of_Call(self, node: ast.Call) -> Any:
        args = [self.of(a) for a in node.args] + [self.of(k.value) for k in node.keywords]
        called = node.func.id if isinstance(node.func, ast.Name) else ""
        if called in ("eval", "exec", "execfile", "compile", "__import__"):
            self.miss(node, f"{called}: what it runs cannot be read")
            return PLAIN
        if called in ("hasattr", "getattr") and len(node.args) > 1:
            if isinstance(node.args[1], ast.Constant):
                got = self.attribute(node, args[0], str(node.args[1].value))
                return PLAIN if called == "hasattr" else got
            self.miss(node, f"{called}: the name it asks for is computed")
            return PLAIN
        func = self.of(node.func)
        if not isinstance(func, Known):
            if isinstance(node.func, ast.Attribute) and node.func.attr in ("append", "insert") and isinstance(node.func.value, ast.Name) and args:
                self.env[node.func.value.id] = merged(self.env.get(node.func.value.id, PLAIN), Listed(args[-1]))
            return args[0] if called in ("list", "tuple", "sorted", "iter", "reversed") and args else PLAIN
        if func.kind == "class":
            return func.name
        if func.entry is None:
            if func.kind not in ("local", "module"):
                self.miss(node, f"{func.name} cannot be called")
            return PLAIN
        if node.keywords or any(isinstance(a, ast.Starred) for a in node.args):
            self.miss(node, f"{func.name}: a keyword or starred argument: the game's functions take plain ones, and they cannot be counted")
        elif not func.entry.args[0] <= len(args) <= func.entry.args[1]:
            self.miss(node, f"{func.name} takes {span_text(func.entry.args)} argument(s), {len(args)} given")
        return func.entry.returns

    def of_Tuple(self, node: ast.Tuple) -> Any:
        return tuple(self.of(e) for e in node.elts)

    def of_List(self, node: ast.List) -> Any:
        return Listed(self.element(tuple(self.of(e) for e in node.elts)))

    def of_Subscript(self, node: ast.Subscript) -> Any:
        owner = self.of(node.value)
        self.of(node.slice)
        if isinstance(owner, tuple):
            at = node.slice.value if isinstance(node.slice, ast.Constant) else None
            return owner[at] if isinstance(at, int) and at < len(owner) else PLAIN
        if isinstance(owner, Listed):
            return owner if isinstance(node.slice, ast.Slice) else owner.of
        return PLAIN

    def of_BoolOp(self, node: ast.BoolOp) -> Any:
        return self.element(tuple(self.of(v) for v in node.values))

    def of_ListComp(self, node: Any) -> Any:
        for part in node.generators:
            self.bind(part.target, self.element(self.of(part.iter)))
            for test in part.ifs:
                self.of(test)
        return Listed(self.of(node.elt))

    of_GeneratorExp = of_ListComp

    def of_Lambda(self, node: ast.Lambda) -> Any:
        self.inside(node.args, lambda: self.of(node.body))
        return PLAIN

    def inside(self, args: ast.arguments, body: Any) -> None:
        """A function's body, read with its parameters (of no class, whatever a name outside is) and with all the script binds."""
        for default in args.defaults:
            self.of(default)
        outside = self.env
        self.join(self.later, outside)
        for arg in [*args.args, *filter(None, (args.vararg, args.kwarg))]:
            self.env[arg.arg] = PLAIN
        body()
        self.env = outside

    # ---- what a statement binds
    @staticmethod
    def element(kind: Any) -> Any:
        if isinstance(kind, tuple):
            return functools.reduce(merged, kind, NOTHING)
        return kind.of if isinstance(kind, Listed) else PLAIN

    def bind(self, target: Any, kind: Any) -> None:
        if isinstance(target, ast.Name):
            self.env[target.id] = kind
        elif isinstance(target, ast.Tuple | ast.List):
            parts = kind if isinstance(kind, tuple) and len(kind) == len(target.elts) else (PLAIN,) * len(target.elts)
            for element, part in zip(target.elts, parts, strict=True):
                self.bind(element, part)
        else:
            self.of(target)

    def visit_Assign(self, node: ast.Assign) -> None:
        kind = self.of(node.value)
        for target in node.targets:
            self.bind(target, kind)

    def visit_For(self, node: ast.For) -> None:
        def once() -> None:
            self.bind(node.target, self.element(self.of(node.iter)))
            self.all_of(node.body)
        self.twice(once)
        self.all_of(node.orelse)

    def visit_While(self, node: ast.While) -> None:
        def once() -> None:
            self.of(node.test)
            self.all_of(node.body)
        self.twice(once)
        self.all_of(node.orelse)

    def visit_If(self, node: ast.If) -> None:
        self.of(node.test)
        before = dict(self.env)
        self.all_of(node.body)
        after, self.env = self.env, before
        self.all_of(node.orelse)
        self.join(after, self.env)

    def visit_Try(self, node: ast.Try) -> None:
        before = dict(self.env)
        self.all_of([*node.body, *node.orelse])
        ways = [self.env]
        for handler in node.handlers:
            self.join(before, ways[0])   # the body may have been left anywhere
            self.visit(handler)
            ways.append(self.env)
        self.join(*ways)
        self.all_of(node.finalbody)

    def all_of(self, statements: list[ast.stmt]) -> None:
        for statement in statements:
            self.visit(statement)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.env[node.name] = Known("local", node.name)
        self.inside(node.args, lambda: self.all_of(node.body))

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.env[node.name] = Known("local", node.name)
        self.generic_visit(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name:
            self.env[node.name] = PLAIN
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.env[alias.asname or alias.name.split(".")[0]] = Known("module", alias.name)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name != "*":
                self.env[alias.asname or alias.name] = self.imported(node, alias.name)

    def imported(self, node: ast.ImportFrom, name: str) -> Any:
        if node.module == "CvPythonExtensions":
            return self.name(node, name)
        if node.module not in MODULES:
            self.miss(node, f"{node.module}.{name}: {node.module} is not a module the list knows")
        return Known("module", f"{node.module}.{name}")

    def generic_visit(self, node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            self.of(child) if isinstance(child, ast.expr) else self.visit(child)


def problems(code: str, api: Names | None = None, **bound: Any) -> list[str]:
    """Every use of a game name in ``code`` that the list does not bear out, and every use the reader cannot follow. ``bound``: names that are
    there before the script, with their types. The script is read twice: a function's body may use what is bound after it."""
    later: dict[str, Any] = {}
    for _ in range(2):
        reader = _Reader(api or names(), bound, later)
        reader.visit(ast.parse(code))
        later = reader.env
    return list(dict.fromkeys(reader.found))


def strict(cls: str, *not_the_games: str) -> Any:
    """Class decorator for a fake of the game's class ``cls`` (or of several, separated by spaces, that one fake stands for): every public
    method must be on the list with its number of arguments. ``not_the_games`` are the fake's own handles, which no script uses."""
    api = names()
    entries = {name: entry for one in cls.split() for name, entry in api.classes[one].items()}

    def hold(fake: type) -> type:
        for name, value in vars(fake).items():
            if name.startswith("_") or name in not_the_games or not inspect.isfunction(value):
                continue
            if name not in entries:
                raise TypeError(f"{fake.__name__}.{name}: {LIST.name} knows no such method of the game's {cls}")
            taken = len(inspect.signature(value).parameters) - 1
            if not entries[name].args[0] <= taken <= entries[name].args[1]:
                raise TypeError(f"{fake.__name__}.{name} takes {taken} argument(s), the game's {name} takes {span_text(entries[name].args)}")
        return fake

    return hold

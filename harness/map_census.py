"""``civ4-test map-census``: generate one map in the game, bring back the census its map script takes, and check a seed against the host.

Both commands run inside a profile run (``--run-dir D``) and are ``new_game.run`` with a census: the same launch, ``Saves`` guard, ini guard,
own-game rule, start detection and end through the automation module. Nothing here launches, asks to quit or signals a game.

* ``run``: one new game with ``new-game``'s own options (the map script, its options, the world settings). ``--seed N`` forces the map
  generator's seed. The census is ``<run>/census-<stamp>.json``; ``new-game-<stamp>.json`` names it.
* ``seed-check --seed N``: whether the game and civ4-map-scripts' host harness make the same draws and the same map, in two launches.
  Layer 1 (``--rng``): the game reseeds the map generator, draws a fixed pattern, and ``tools/harness --verify-rng`` replays it. The map of
  that launch is a throwaway. Layer 2 (``--map``): the game generates with the forced seed, the host harness generates with what the census
  reports, and ``tools/harness --compare`` compares the two. Without ``--rng`` or ``--map`` both run, and the first failure ends the
  command: no second launch follows it. A difference in layer 2 is a lead, not proof (civ4-map-scripts ``docs/harness-parity.md``, "Limits").
  What layer 2 needs is checked before the first launch (``map_layer_problems``): the host harness generates with the sea level and the
  climate at index ``HOST_INDEX`` only, and must be able to run the generator from ``--generators-dir`` (a trial). A census taken before the
  start positions were placed is compared without them, on copies, and the output and the result file say so. A later census without them
  could not read them: it is compared as it is, which differs there, and both say why, in the census's own words.

**How the census reaches the game.** The census module (civ4-map-scripts ``strip/census.py``) is never part of a pack stage, and the manager's
launch hands no environment variable on. The run-scoped wrapper map script carries both (``mapscript_wrapper.Census``): it sets the module's
variables in the game's own process and answers the script's own import of the module, before any function of the script runs. The wrapper stays
the one placed file, ledgered and removed. The script must be one built on that package (Flexible Space): any other is refused before
the launch, because it takes no census.

**The file.** The game writes it into its own ``Logs`` folder, inside the prefix, under a name of this run. It is moved into the run folder,
also after a run that failed (then with a half-written ``.tmp`` of it, as ``partial-census-<stamp>.json``); while a game is up it is left
there, and named.

Exit codes: ``new-game``'s (0, 1, 2, 3, 4, 5, 12, 16, 130; 1 is also a map script or a census module that did not load), and here 1 also a seed
the game did not take, a census that broke off, or a layer that differs; 5 also a host harness that could not do its part; 6 no census in
``--census-timeout``; 8 the game ended before its census was there. A ``Saves`` folder or an ini that was not put back is 5, whatever became of
the census. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder
import common  # noqa: E402
import config  # noqa: E402
import launch as L  # noqa: E402
import launch_hold as LH  # noqa: E402
import mapscript_wrapper as mw  # noqa: E402
import new_game as ng  # noqa: E402
import save_runs as sr  # noqa: E402
from common import EXIT_IO, EXIT_OK, HarnessError  # noqa: E402
from config import ConfigError  # noqa: E402
from repl_client import mod_root  # noqa: E402

EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED = ng.EXIT_FAILED, ng.EXIT_USAGE, ng.EXIT_REFUSED
SCHEMA = "c2c-mapgen-census"                       # civ4-map-scripts docs/census-format.md
PACKAGE = "cmlpack_flexible_space"
CENSUS_MODULE = PACKAGE + ".strip.census"
CENSUS_FILE = pathlib.PurePosixPath("mapscripts", PACKAGE, "strip", "census.py")
HOST_HARNESS = pathlib.PurePosixPath("tools", "harness")
FAKE_INNER = "C2C_FakeInner"                       # the host harness's own generator: it takes no --profile
OUT_ENV, SEED_ENV, PROBE_ENV = "C2C_CENSUS_OUT", "C2C_CENSUS_RNG_SEED", "C2C_CENSUS_RNG_PROBE"
SEED_MAX = 2**32 - 1
BROKEN_OFF = "census failed part way"              # census.py's own warning: what follows the error is missing
BEFORE_STARTS = "afterGeneration"                  # the stage of a census taken before the start positions were placed
NO_STARTS = "start positions not compared: the game's census was taken before they were placed"
STARTS_WARNING = "cannot read starting plots"       # census.py's own warning, with the error
HOST_INDEX = 1                                     # tools/harness/engine.py: the sea level and the climate of every host map
HOST_SETTINGS = (("SeaLevel", "--sea-level", "CIV4SeaLevelInfo.xml"), ("Climate", "--climate", "CIV4ClimateInfo.xml"))
# The generators Flexible Space offers, in its own order, and its default: asked of the map script itself. It imports the engine's module by
# name and uses nothing of it here, so an empty one stands in.
OFFERED = f"""import contextlib, json, sys, types
sys.modules["CvPythonExtensions"] = types.ModuleType("CvPythonExtensions")
sys.path.insert(0, sys.argv[1])
with contextlib.redirect_stdout(sys.stderr):
    from {PACKAGE}.strip import flexible, profiles
    profiles.load_all()
    names = [p.name for p in flexible.sorted_profiles(sys.argv[2])]
print(json.dumps([names, flexible.PREFERRED_DEFAULT]))
"""
# A Giant map takes minutes: one generator hook alone took 449 s in a recorded census (C2C, Totestra). The menu wait needs no more room: the
# console's heartbeat is stale while the game generates, and a stale status does not count as the menu.
GENERATE_TIMEOUT = 1800.0
CENSUS_TIMEOUT = 30.0                              # not measured: the script's last hook runs before the game reports itself loaded


def checkout(args: argparse.Namespace) -> pathlib.Path:
    """The civ4-map-scripts checkout, with its census module and its host harness in place."""
    repo = config.need(config.map_scripts_repo(args.map_scripts_repo), "civ4-map-scripts checkout", "--map-scripts-repo", config.ENV_MAP_SCRIPTS,
                       "map_scripts_repo")
    for rel in (CENSUS_FILE, HOST_HARNESS / "__main__.py"):
        if not (repo / rel).is_file():
            raise HarnessError(f"{repo} has no {rel}: is it the civ4-map-scripts checkout?", EXIT_IO)
    return repo


def check_seed(seed: int | None) -> None:
    if seed is not None and not 0 <= seed <= SEED_MAX:
        raise HarnessError(f"--seed is a whole number from 0 to {SEED_MAX}", EXIT_USAGE)


def free_name(folder: pathlib.Path, stem: str) -> pathlib.Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in range(1, 100):
        path = folder / f"{stem}-{stamp}{'' if n == 1 else f'-{n}'}.json"
        if not path.exists():
            return path
    raise HarnessError(f"no free {stem} name in {folder}", EXIT_IO)


def census_problem(doc: dict, seed: int | None, probe: bool) -> str | None:
    """Why this census is not the one the run asked for, or None."""
    notes = "; ".join(str(w) for w in doc.get("warnings") or []) or "no warning in it"
    if (doc.get("grid") or {}).get("width") is None:
        return f"the census holds no map ({notes})"
    if BROKEN_OFF in notes or not (doc.get("regions") or {}).get("earth"):
        return f"the census broke off, so it does not describe the whole map ({notes})"
    if seed is None:
        return None
    if probe:
        got = (doc.get("rng_probe") or {}).get("seed")
        return None if got == seed else f"the game made no RNG probe with seed {seed} ({notes})"
    source = str(doc.get("seed_source"))
    if doc.get("seed") != seed or "forced" not in source:
        return f"the game did not take the forced seed {seed}: the census says {doc.get('seed')} ({source}; {notes})"
    return None


def describe(doc: dict) -> str:
    grid, earth = doc.get("grid") or {}, (doc.get("regions") or {}).get("earth") or {}
    land = (earth.get("land_water") or {}).get("land_fraction")
    return (f"{(doc.get('generator') or {}).get('name')}, {grid.get('width')}x{grid.get('height_total')} plots, land "
            + (f"{land:.3f}" if isinstance(land, (int, float)) else "unknown") + f", seed {doc.get('seed')} ({doc.get('seed_source')}), taken at "
            f"{doc.get('stage')}, {len(doc.get('fallbacks') or [])} fallback(s), {len(doc.get('warnings') or [])} warning(s)")


class Census:
    """The census of one new game: what the wrapper brings, the file in the game's ``Logs`` folder, and its copy in the run folder."""

    def __init__(self, args: argparse.Namespace, repo: pathlib.Path, step: str, seed: int | None, probe: bool = False,
                 compared: bool = False) -> None:
        self.args, self.repo, self.step, self.seed, self.probe, self.compared = args, repo, step, seed, probe, compared
        self.host: pathlib.Path | None = None          # where the game writes it
        self.run_dir: pathlib.Path | None = None
        self.path: pathlib.Path | None = None          # its copy in the run folder
        self.doc: dict = {}
        self.players: str | None = None

    def brought(self, run_, ready: LH.Ready) -> mw.Census:
        target = mw.find_target(mod_root(self.args), mw.check_name(self.args.map_script))
        if PACKAGE not in target.read_text(encoding="utf-8", errors="replace"):
            raise HarnessError(f"{self.args.map_script} takes no census: it is not built on {PACKAGE} ({target})", EXIT_REFUSED)
        host = ready.ini.parent / "Logs" / f"CefCensus-{run_.run_id}-{time.strftime('%Y%m%d-%H%M%S')}.json"
        compat = ready.compatdata()
        seen = L.windows_path_for_game(host, compat, []) if compat is not None else None
        if seen is None:
            raise HarnessError(f"{host} is not inside the install's prefix (status names {ready.status.prefix})", EXIT_IO)
        if host.exists():
            raise HarnessError(f"{host} exists; a census is never written over a file", EXIT_REFUSED)
        self.host, self.run_dir = host, run_.run_dir
        env = {OUT_ENV: seen, SEED_ENV: None if self.seed is None else str(self.seed), PROBE_ENV: "1" if self.probe else None}
        return mw.Census(CENSUS_MODULE, (self.repo / CENSUS_FILE).read_text(encoding="utf-8"), env)

    def after_game(self, _repl, observed: dict[str, str]) -> dict:
        """The census of the new game that is up: waited for, moved into the run folder and checked. ``new_game.run``'s hook."""
        assert self.host is not None
        host = self.host
        self.players = observed.get("players")

        def there() -> str | None:
            try:
                doc = json.loads(host.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            self.doc = doc if isinstance(doc, dict) and doc.get("schema") == SCHEMA else {}
            return "census" if self.doc else None

        try:
            L.wait_until(there, self.args.census_timeout, sr.GameProc(None, any_game=True), f"the census {host}", poll=min(self.args.poll, 1.0))
        except L.RunError as exc:
            raise ng.NewGameStop(f"{exc}. The game's logs hold no error of the wrapper; the lines `[CefNewGame]` and `[C2C-SpaceStrip]` of "
                                 "PythonDbg.log say what the map script did",
                                 exc.code, "census-missing") from exc
        self.keep()
        print(f"{self.step}: census {self.path}: {describe(self.doc)}")
        wrong = census_problem(self.doc, self.seed, self.probe)
        if wrong:
            raise ng.NewGameStop(wrong, EXIT_FAILED, "census-refused")
        found = {"path": str(self.path), "seed": self.doc.get("seed"), "seed_source": self.doc.get("seed_source"),
                 "stage": self.doc.get("stage"), "rng_probe": self.probe}
        why = self.no_starts() if self.compared else None
        if why:
            found["not_compared" if self.before_starts() else "starts_missing"] = why
        return {"census": found}

    def before_starts(self) -> bool:
        return self.doc.get("starts") is None and self.doc.get("stage") == BEFORE_STARTS

    def no_starts(self) -> str | None:
        """Why the census holds no start positions, from the census itself: its stage, or its own warning. None when it holds them."""
        if self.doc.get("starts") is not None:
            return None
        if self.before_starts():
            return NO_STARTS
        said = [str(w) for w in self.doc.get("warnings") or [] if STARTS_WARNING in str(w)]
        return f"the game's census, taken at {self.doc.get('stage')}, has no start positions: {said[0] if said else 'it gives no reason'}"

    def moved(self, source: pathlib.Path, stem: str) -> pathlib.Path:
        """``source`` moved into the run folder (a name of its own, never over a file)."""
        assert self.run_dir is not None
        data = source.read_bytes()
        path = free_name(self.run_dir, stem)
        with open(path, "xb") as fh:
            fh.write(data)
        source.unlink()
        return path

    def keep(self) -> None:
        assert self.host is not None
        self.path = self.moved(self.host, "census")

    def leftovers(self) -> None:
        """After the run, however it ended: what is still in the game's ``Logs`` folder under this run's name (the census, and the ``.tmp`` the
        game writes it through) is moved too, unless a game may still write it."""
        if self.host is None:
            return
        for source, stem in ((self.host, "census"), (self.host.with_name(self.host.name + ".tmp"), "partial-census")):
            if not source.exists():
                continue
            if common.game_running():
                print(f"{self.step}: a game is still up; its census stays at {source}", file=sys.stderr)
                continue
            try:
                print(f"{self.step}: left by the game, now {self.moved(source, stem)}")
            except (OSError, HarnessError) as exc:
                print(f"{self.step}: the census could not be moved into the run folder and stays at {source} ({exc})", file=sys.stderr)

    def take(self, preflight=None) -> int:
        """One launch: the new game, its census, its end. The exit code of ``new_game.run``, with its ``preflight``."""
        try:
            return ng.run(self.args, self.step, after_game=self.after_game, preflight=preflight, census=self.brought)
        finally:
            self.leftovers()


# ------------------------------------------------------------------------------------------------ the host harness

def host(repo: pathlib.Path, *words: str) -> list[str]:
    return [sys.executable, "-I", "-B", str(repo / HOST_HARNESS), *words]


def generate_words(doc: dict | None, seed: int, out: pathlib.Path | str, generators: pathlib.Path, players: str | None) -> list[str]:
    """The host harness's options for the map the census describes (``doc`` None: a dry run, with placeholders)."""
    words = ["--seed", str(seed), "--stable", "--out", str(out), "--generators-dir", str(generators)]
    if doc is None:
        return [*words, "--profile", "<generator.name>", "--world-size", "<options.world_size>", "--option", "<options.custom>"]
    options = doc.get("options") or {}
    name = (doc.get("generator") or {}).get("name")
    if name and name != FAKE_INNER:
        words += ["--profile", str(name)]
    for key, word in (("world_size", "--world-size"), ("space_bodies", "--space-bodies")):
        if options.get(key) is not None:
            words += [word, str(options[key])]
    count = str(len(doc["starts"])) if doc.get("starts") else players
    if count and count.isdigit():
        words += ["--players", count]
    for index, value in sorted((options.get("custom") or {}).items(), key=lambda kv: int(kv[0])):
        words += ["--option", f"{index}={value}"]
    return words


def host_run(argv: list[str], dry_run: bool) -> int:
    print("  $ " + " ".join(L.shq(a) for a in argv), flush=True)
    return 0 if dry_run else subprocess.run(argv, check=False).returncode


def checked(rc: int) -> int:
    """The host harness's answer to a check, as this command's exit code: 0 the same, 1 different, anything else a check that was not made."""
    return rc if rc in (EXIT_OK, EXIT_FAILED) else EXIT_IO


def error_line(text: str) -> str:
    """The first line of the error in a program's standard error: the exception's own line of a traceback, or the last line."""
    lines = text.strip().splitlines() or [""]
    start = max((i for i, line in enumerate(lines) if line.startswith("Traceback (")), default=None)
    if start is not None:
        lines = [line for line in lines[start + 1:] if line and not line[0].isspace()][:1] or lines
    return lines[-1]


def info_type(mod: pathlib.Path, name: str, index: int) -> str:
    """The type name at ``index`` in the mod's own ``Assets/XML/GameInfo/<name>`` (the lists differ from mod to mod)."""
    path = mod / "Assets" / "XML" / "GameInfo" / name
    try:
        return [e.text.strip() for e in ET.parse(path).iter() if e.tag.rpartition("}")[2] == "Type" and e.text][index]
    except (OSError, ET.ParseError, IndexError) as exc:
        raise HarnessError(f"{path} does not say which value has index {index}, the only one the host harness follows ({exc})", EXIT_IO) from exc


def setting_problems(args: argparse.Namespace, ready: LH.Ready) -> list[tuple[int, str]]:
    """The sea level and the climate this launch would have (an option's, or as the ini holds them) where the host harness cannot follow."""
    plan = mw.MapPlan("wrapper", mw.WRAPPER_NAME, args.map_script, None, {})
    try:
        text, _changed = ng.ini_for_launch(ready.ini.read_bytes().decode("latin-1"), ng.ini_sets(args, plan))
    except L.RunError:
        return []     # a key the ini lacks: new_game.run names it
    out = []
    for key, option, xml in HOST_SETTINGS:
        has, wants = ng.ini_value(text, "GAME", key), info_type(mod_root(args), xml, HOST_INDEX)
        if (has or "").lower() != wants.lower():
            out.append((EXIT_USAGE, f"layer map cannot follow {key} = {has}: the host harness always generates with {wants}; give `{option} {wants}`"))
    return out


def generator_of(args: argparse.Namespace, repo: pathlib.Path) -> str:
    """The generator the new game will use: the script's option 0 as ``--map-option`` pins it, else its default."""
    argv = [sys.executable, "-I", "-B", "-c", OFFERED, str(repo / CENSUS_FILE.parts[0]), str(mod_root(args) / mw.MAP_FOLDERS[0])]
    done = subprocess.run(argv, check=False, capture_output=True, text=True)
    try:
        names, default = json.loads(done.stdout)
        chosen = mw.parse_options(args.map_option).get(0, -1)
        return names[chosen] if 0 <= chosen < len(names) else default if default in names else names[0]
    except (ValueError, IndexError) as exc:
        raise HarnessError(f"the generators {args.map_script} offers could not be told: {error_line(done.stderr) or exc}", EXIT_IO) from exc


def generator_problems(args: argparse.Namespace, repo: pathlib.Path) -> list[tuple[int, str]]:
    """A trial of the host harness with that generator, on its smallest map and with no output: 2 cannot start, 1 an error in the generator."""
    name = generator_of(args, repo)
    argv = host(repo, "--profile", name, "--world-size", "0", "--seed", str(args.seed), "--generators-dir", str(generators_dir(args)), "--out", os.devnull)
    done = subprocess.run(argv, check=False, capture_output=True, text=True)
    if done.returncode == 0:
        return []
    return [(EXIT_IO, f"layer map: the host harness cannot run the generator {name} from {generators_dir(args)} (exit {done.returncode}): "
                      f"{error_line(done.stderr)}. Name a folder with copies that run on Python 3 with --generators-dir")]


def map_layer_problems(args: argparse.Namespace, repo: pathlib.Path):
    """What would make layer 2 fail whatever the game does, as the ``new_game.run`` preflight of the first launch."""
    return lambda _run, ready: setting_problems(args, ready) + generator_problems(args, repo)


def layer_rng(args: argparse.Namespace, repo: pathlib.Path, preflight=None) -> int:
    census = Census(args, repo, "seed-check rng", args.seed, probe=True)
    rc = census.take(preflight)
    if rc != EXIT_OK:
        return rc
    return checked(host_run(host(repo, "--verify-rng", str(census.path or "<census>")), args.dry_run))


def without_starts(census: Census, made: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """Copies of the game's census and the host's with no ``starts``, beside the originals."""
    assert census.run_dir is not None and census.path is not None
    copies = []
    for source, stem in ((census.path, "compared-game"), (made, "compared-host")):
        doc = json.loads(source.read_text(encoding="utf-8"))
        doc.pop("starts", None)
        path = free_name(census.run_dir, stem)
        with open(path, "x", encoding="utf-8") as fh:
            fh.write(json.dumps(doc, indent=1, sort_keys=True) + "\n")
        copies.append(path)
    return copies[0], copies[1]


def layer_map(args: argparse.Namespace, repo: pathlib.Path, preflight=None) -> int:
    census = Census(args, repo, "seed-check map", args.seed, compared=True)
    rc = census.take(preflight)
    if rc != EXIT_OK:
        return rc
    out = "<host census>" if args.dry_run or census.run_dir is None else free_name(census.run_dir, "host-census")
    words = generate_words(None if args.dry_run else census.doc, args.seed, out, generators_dir(args), census.players)
    if host_run(host(repo, *words), args.dry_run) != 0:
        print("seed-check map: the host harness made no map; nothing was compared (a real generator is Python 2 code: --generators-dir)", file=sys.stderr)
        return EXIT_IO
    game: pathlib.Path | str = census.path or "<census>"
    why = None if args.dry_run else census.no_starts()
    if why:
        print(f"seed-check map: {why}")
        if census.before_starts():
            game, out = without_starts(census, pathlib.Path(out))
    return checked(host_run(host(repo, "--compare", str(game), str(out), *(["--exact"] if args.exact else [])), args.dry_run))


def generators_dir(args: argparse.Namespace) -> pathlib.Path:
    return pathlib.Path(args.generators_dir) if args.generators_dir else mod_root(args) / mw.MAP_FOLDERS[0]


def cmd_run(args: argparse.Namespace) -> int:
    check_seed(args.seed)
    return Census(args, checkout(args), "map-census", args.seed).take()


def cmd_seed_check(args: argparse.Namespace) -> int:
    check_seed(args.seed)
    repo = checkout(args)
    layers = [(name, fn) for name, fn, asked in (("rng", layer_rng, args.rng), ("map", layer_map, args.map)) if asked or not (args.rng or args.map)]
    if any(name == "map" for name, _fn in layers):   # before the first launch, not after it
        if args.size:
            raise HarnessError("--size pins the map's size, which the host harness cannot follow; use --world-size, or --rng alone", EXIT_USAGE)
        if not generators_dir(args).is_dir():
            raise HarnessError(f"--generators-dir {generators_dir(args)} is not a folder", EXIT_IO)
    first = map_layer_problems(args, repo) if any(name == "map" for name, _fn in layers) else None
    for i, (name, fn) in enumerate(layers):
        print(f"seed-check: layer {name}, seed {args.seed}")
        try:
            rc = fn(args, repo, first if i == 0 else None)
        except (L.RunError, HarnessError) as exc:
            print(f"seed-check {name}: {exc}", file=sys.stderr)
            rc = exc.code
        if args.dry_run and rc == EXIT_OK:
            continue
        print(f"seed-check: layer {name} {'PASS' if rc == EXIT_OK else f'FAILED (exit {rc})'}")
        if rc != EXIT_OK:
            if layers[i + 1:]:
                print("seed-check: not run: " + ", ".join(n for n, _fn in layers[i + 1:]))
            return rc
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="civ4-test map-census", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    one = sub.add_parser("run", help="one new game and its census")
    one.add_argument("--seed", type=int, help="force the map generator's seed (default: the game's own; the census records it)")
    both = sub.add_parser("seed-check", help="a seed in the game against the host harness: the draws, then the whole map")
    both.add_argument("--seed", type=int, required=True, help="the seed to force")
    both.add_argument("--rng", action="store_true", help="only layer 1: the draws of the game's map generator")
    both.add_argument("--map", action="store_true", help="only layer 2: the whole map")
    both.add_argument("--generators-dir", help="where the host harness imports the real generator from (default: the installed mod's PrivateMaps)")
    both.add_argument("--exact", action="store_true", help="layer 2 with no tolerance")
    for q, fn in ((one, cmd_run), (both, cmd_seed_check)):
        ng.add_new_game_options(q, load_timeout=GENERATE_TIMEOUT)
        ng.add_path_options(q)
        q.add_argument("--map-scripts-repo", help=f"the civ4-map-scripts checkout (default: {config.ENV_MAP_SCRIPTS} or [paths] map_scripts_repo)")
        q.add_argument("--census-timeout", type=float, default=CENSUS_TIMEOUT,
                       help=f"seconds for the census once the new game is up (default {CENSUS_TIMEOUT:g})")
        q.set_defaults(fn=fn)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except ConfigError as exc:
        print(f"map-census: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (L.RunError, HarnessError) as exc:
        print(f"map-census: {exc}", file=sys.stderr)
        return exc.code
    except OSError as exc:
        print(f"map-census: a file operation failed: {exc}", file=sys.stderr)
        return EXIT_IO


if __name__ == "__main__":
    raise SystemExit(main())

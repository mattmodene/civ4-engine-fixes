"""Phase A of the session driver: make the 8 maps, in one profile run (the loader and the module applied, `civ4-test profile apply`).

A+ first (`--multi`): ONE launch per probe variant, the probe's size switched through the console between maps (two launches
for the eight maps: the stock probe for the three tall saves, the land-to-the-top variant for the five marker maps); the first size
is in the probe copy `multi_maps.py install-probe --size` places. It is unproven in game, so every step checks its own result and
stops at the first surprise, naming the maps left for the fallback.
Fallback (no `--multi`): one launch per map through `civ4-test spike make-save --run-dir D`, which keeps all its own gates.
The operator clicks Custom Game, `SizeProbe`, Start for every map.
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys
import time

import saves_plan
import session_checks as sc
import session_driver as d
from guided.game import newest_launch_log
from guided.prompts import AGENT_MARK

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # python3 -I does not add the script folder: the harness folder
sys.path.insert(0, str(HERE))


def entries(group: str | None) -> list[saves_plan.Entry]:
    return [e for e in saves_plan.PLAN if group in (None, "all") or e.probe == group]


def multi_steps(group: list[saves_plan.Entry]) -> list[d.Step]:
    steps = []
    for i, e in enumerate(group):
        nxt = group[i + 1] if i + 1 < len(group) else None
        acts = (f"msave:{e.name}:{e.w}x{e.h}",) + ((f"setsize:{nxt.w}x{nxt.h}",) if nxt else ())
        steps.append(d.Step(f"a-{e.name}", e.name, (e.w, e.h), "newgame", None, e.probe, d.route_checks(e.w, e.h), actions=acts,
                            ask=f"Custom Game, map SizeProbe, change nothing, Start (this one becomes {e.name}, {e.w}x{e.h})"))
    return steps


def per_launch_commands(group: list[saves_plan.Entry], run_dir: pathlib.Path | str = "<run folder>") -> list[list[str]]:
    """One `civ4-test spike make-save` per map, each in the phase's profile run."""
    out = []
    for e in group:
        cmd = [str(d.DISPATCHER), "spike", "make-save", "--run-dir", str(run_dir), "--name", e.name, "--probe-size", f"{e.w}x{e.h}"]
        if e.probe == "landfull":
            cmd += ["--probe-source", str(d.PROBE_VARIANT)]
        out.append(cmd)
    return out


def main(args: argparse.Namespace, run=subprocess.run, env=None) -> int:
    group = getattr(args, "group", None) or "all"
    todo = entries(group)
    if args.multi and group == "all":
        print("session_driver.py A --multi needs --group stock or --group landfull (one probe variant per launch)", file=sys.stderr)
        return 2
    plan = d.lifecycle_plan("A", "<run folder>", getattr(args, "restage", False))
    why = d.preflight_live(plan, run)
    if why and not args.dry_run:
        for w in why:
            print("session_driver.py: STOP: " + w, file=sys.stderr)
        return 4
    if args.dry_run:
        print(("WOULD STOP: " + "; ".join(why)) if why else "preflight ok")
        print(f"phase A ({'A+ one launch' if args.multi else 'one launch per map'}), {len(todo)} map(s)")
        for k in ("install", "verify", "uninstall"):
            for cmd in plan[k]:
                print(f"  {k}: {' '.join(cmd)}")
        if args.multi:
            print(f"  probe: multi_maps.py install-probe --size {todo[0].w}x{todo[0].h}"
                  + (f" --probe-source {d.PROBE_VARIANT}" if group == "landfull" else ""))
            print(f"  launch: {' '.join(plan['launch'])}")
            for st in multi_steps(todo):
                print(f"  step {st.id}: {st.ask}; actions {list(st.actions)}")
        else:
            for cmd in per_launch_commands(todo):
                print("  " + " ".join(cmd))
        return 4 if why else 0
    run_dir = d.new_run_dir("A")
    plan = d.lifecycle_plan("A", run_dir, getattr(args, "restage", False))
    if args.multi:
        py = [sys.executable, "-I", str(HERE.parent / "probe" / "multi_maps.py")]
        install = py + ["install-probe", "--size", f"{todo[0].w}x{todo[0].h}"] + (["--probe-source", str(d.PROBE_VARIANT)] if group == "landfull" else [])
        plan["install"] = plan["install"] + [install]
        plan["uninstall"] = [py + ["remove-probe"]] + plan["uninstall"]
        return d.run_session("A+" + group, plan, multi_steps(todo), d.VIEW_FILE, run_dir)
    say = lambda m: print(m, file=sys.stderr)  # noqa: E731
    worst, failed = 0, False
    try:
        for cmd in plan["install"] + plan["verify"]:
            if d.run_step(cmd, run).returncode != 0:
                print("session_driver.py: STOP: " + " ".join(cmd[1:]) + " failed; nothing was launched", file=sys.stderr)
                failed = True
                break
        if not failed:
            env = env or d.default_env(run_dir)
            for e, cmd in zip(todo, per_launch_commands(todo, run_dir)):
                since = time.time()
                # not an operator block of its own: the make-save child opens the live one (its own banner, desktop notification and ack state record), so a
                # second block here would be a second notification for the one wait
                print(AGENT_MARK + f"next, {e.name} (map {e.w}x{e.h}): make-save asks you to go Main Menu -> Custom Game -> map SizeProbe -> change nothing -> Start", flush=True)
                rc = run(cmd).returncode
                log = newest_launch_log(env.game_dir, since) if getattr(env, "game_dir", None) else None
                state = "PASS" if rc == 0 else "FAIL"
                if log is not None:
                    print(f"{state} {e.name}: make-save exit {rc}; textures: {sc.texture_check(log.read_text(errors='replace'))[1]}", flush=True)
                else:
                    print(f"{state} {e.name}: make-save exit {rc}; no loader log of this launch found", flush=True)
                if rc != 0:
                    worst = 1
                    print(f"STOP: {e.name} failed; the maps after it were not made", file=sys.stderr)
                    break
    except KeyboardInterrupt:
        say("session_driver.py: interrupted; the game was not touched")
        worst = d.EXIT_INTERRUPTED
    finally:
        clean = d.gated_uninstall(plan["uninstall"], env or d.default_env(run_dir), say, run)
    if failed:
        return 4 if clean else d.EXIT_CLEANUP
    return worst or (0 if clean else d.EXIT_CLEANUP)

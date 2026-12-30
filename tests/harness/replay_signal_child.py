"""The child process of ``test_replay_signals.py``: one replay over the fake manager and the synthetic engine that stops at named points
until its parent has signalled it by process id. Not a test module of its own (its name keeps pytest's collection off it); the parent
passes it to pytest by path, with the points in ``CIV4_SIGNAL_PLAN``."""

from __future__ import annotations

import json
import os
import pathlib
import time

from fake_manager import answer
from test_profile_run import happy, world  # noqa: F401
from test_replay import INI, RUN_IDS, argv, launches, rig, script  # noqa: F401
from test_signal_hold import restores

import launch as L
import loader_logs
import manager as mgr
import profile_run as pr
import replay
import save_runs as sr

PLAN_ENV = "CIV4_SIGNAL_PLAN"


def test_child(rig, monkeypatch):  # noqa: F811
    plan = json.loads(os.environ[PLAN_ENV])
    mail = pathlib.Path(plan["mail"])
    wanted = [(p["point"], p.get("nth", 1)) for p in plan["stops"]]
    reached: dict[str, int] = {}
    stops: list[int] = []

    def stop(point: str) -> None:
        reached[point] = reached.get(point, 0) + 1
        if (point, reached[point]) not in wanted:
            return
        k = wanted.index((point, reached[point]))
        stops.append(k)
        (mail / f"at-{k}").touch()
        deadline = time.monotonic() + 30
        while not (mail / f"go-{k}").exists():   # where the signal may be let through, it raises out of this wait
            if time.monotonic() > deadline:
                raise AssertionError(f"the parent never answered at {point}")
            time.sleep(0.005)
        time.sleep(0.02)

    def wrap(owner, name: str, point, after: bool = True) -> None:
        real = getattr(owner, name)

        def wrapper(*a, **k):
            where = point(*a, **k) if callable(point) else point
            if after:
                out = real(*a, **k)
                stop(where)
                return out
            stop(where)
            return real(*a, **k)

        monkeypatch.setattr(owner, name, wrapper)

    def which(_self, name, *_a, **k):
        side = "restore" if name == "play" else "apply"
        return f"{side}-{'confirmed' if k.get('yes') is not None else 'dry'}"

    wrap(mgr.Manager, "profile_new", "profile-new")
    wrap(mgr.Manager, "apply", which)
    wrap(mgr.Manager, "profile_delete", "profile-delete")
    wrap(sr, "_start", "start")
    wrap(replay.saves, "prepare_save_copy", "save-copy")
    wrap(replay.SG.SavesGuard, "__enter__", "saves-backup")
    wrap(L.IniGuard, "write", "ini-guard")
    wrap(replay.LH, "start_game", "launched")
    wrap(replay.repl_client, "in_loaded_game", "loading", after=False)
    wrap(replay.dp, "read_state", "reading")
    wrap(replay.repl_client, "play_one_turn", "turn-played")
    wrap(replay, "record_modules", "recorded")
    wrap(replay.ng, "end_game", "quit")
    wrap(L.IniGuard, "restore", "ini-restored")
    wrap(replay.SG.SavesGuard, "__exit__", "saves-restored")
    wrap(loader_logs, "session_end", "session-end")
    wrap(pr, "independent_restore_check", "checked")

    ids = [f"test-{i}" for i in RUN_IDS]
    # per run, how far it gets: "whole" (its game is launched), "checked" (the applied profile was read back before the launch) or "early"
    for n, kind in enumerate(plan["answers"]):
        if kind == "whole":
            script_one(rig, n)
        else:
            happy(rig)
            if kind == "checked":
                rig.fake.add(*[answer("status-reported", patch={"stdout:installs.0.applied.name": ids[n]}) for _ in range(2)])
            restores(rig, ids[n])
    saves_dir = rig.docs / "Saves"
    (saves_dir / "single" / "mine.CivBeyondSwordSave").write_bytes(b"the player's own save")
    save_before = rig.save.read_bytes()

    code = replay.main(argv(rig))

    runs = [p for p in (rig.out / "a", rig.out / "b") if (p / "run.json").is_file()]
    confirmed = [c[2] for c in rig.fake.calls if c[:2] == ["profile", "apply"] and "--yes" in c]
    (mail / "result.json").write_text(json.dumps({
        "code": code, "stops": stops, "runs": [p.name for p in runs],
        "restored": [(p / pr.RESTORED_FILE).is_file() for p in runs], "launches": len(launches(rig)), "quits": rig.console.quits,
        "confirmed": confirmed, "verdict": (rig.out / replay.VERDICT).exists(), "ini": rig.ini.read_bytes() == INI.encode(),
        "saves": sorted(p.name for p in saves_dir.rglob("*") if p.is_file() and p.suffix == ".CivBeyondSwordSave"),
        "mine": (saves_dir / "single" / "mine.CivBeyondSwordSave").read_bytes() == b"the player's own save",
        "save": rig.save.read_bytes() == save_before}))


def script_one(w, n: int) -> None:
    """``test_replay.script`` for the n-th run alone."""
    import test_replay

    real = test_replay.RUN_IDS
    test_replay.RUN_IDS = real[n:]
    try:
        script(w, 1)
    finally:
        test_replay.RUN_IDS = real

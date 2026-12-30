#!/usr/bin/env python3
"""Not a test and not part of `make check`: it reads this computer's real process table, so it runs only with no game up. It starts and ends many
short processes and asks the harness's game check (`common.game_running`) all the while. Exit 0: it never saw a game; 1: it did, with the pid and
the reason; 3: a game is up, nothing was measured. The count of single looks beside it shows that the load does provoke its false answer.

    python3 -I -B tests/harness/stress_game_check.py [seconds] [starters]
"""

from __future__ import annotations

import pathlib
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent.parent / "harness"))

import common  # noqa: E402

# A starter is a process of its own and ends by itself. Its children are zombies for a while, so that a look lists them and reads some as they go.
STARTER = """
import subprocess, sys, time
end, started = time.monotonic() + float(sys.argv[1]), 0
while time.monotonic() < end:
    batch = [subprocess.Popen(["true"], stdin=subprocess.DEVNULL) for _ in range(40)]
    time.sleep(0.05)
    for child in batch:
        child.wait()
        time.sleep(0.0005)
    started += len(batch)
print(started)
"""


def main(argv: list[str]) -> int:
    seconds, starters = float(argv[0]) if argv else 40.0, int(argv[1]) if len(argv) > 1 else 6
    up = common.game_up()
    if up:
        print(f"{up}: nothing measured")
        return common.EXIT_RUNNING
    running = [subprocess.Popen([sys.executable, "-I", "-c", STARTER, str(seconds)], stdout=subprocess.PIPE, text=True) for _ in range(starters)]
    bare = looks = 0
    seen: list[str] = []
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        bare += common._gp._look(common.PROC_ROOT)[0].state == common.STATE_RUNNING
        found = common.game_up()
        looks += 1
        if found:
            seen.append(found)
    started = sum(int(child.communicate()[0]) for child in running)
    print(f"{looks} checks in {seconds:.0f} s beside {started} short processes: a single look said running {bare} times, the check {len(seen)}")
    for text in seen[:5]:
        print("  " + text)
    return 1 if seen else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

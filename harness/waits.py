"""The harness's measured waits: one place for every bound that was retuned from recorded run timings (owner, 2026-12-18:
"update the timeouts so that they're shorter and/or timed better"; owner design rule: no limit based on a guess).

Each value says its data basis: the samples (n), the largest measured duration, the runs, and the margin taken. The timings are this
project's own run logs (`session.log`, `launch_hold.log`, the loader's session log and the map dumps' ``*.timings.json`` under
the harness output root's ``spikes/runs/``: runs ``20261215-225958`` to ``m2-20261218-170937``), read by their timestamps. All were taken on
the Steam build under Proton, Caveman2Cosmos, a Small map (84 x 56 plots, 4704 plots), the automation module and the loader's map watch
armed. A bound is never lowered below what a measured sample needs; a wait with no measurement keeps its old value and is listed in
`harness/INDEX.md` (§ Waits) as unmeasured. A bigger map, a colder machine or a slower disk than these runs may need a longer bound:
every wait below ends with a named refusal that says which bound ran out, never a silent pass.
"""

from __future__ import annotations

# --- the load verdict (`civ4-test auto load`, `spike await-load`, `console_load.verify`, the guided load) -------------------------------------
# Console route: `auto load` asked the running game to load a save; the loader's map watch logged `event=ready origin=load` 0.87 s after the
# `reset` event in the two console loads that reached the game (n=2: 0.87 s in m2-20261218-164458 and 0.87 s in m2-20261218-170937). The whole `auto load` step (request, verdict, the verifying map dump) took 7 s at most (n=1
# completed, m2-20261218-170937 R0.05; the dump alone 4.06 to 4.22 s, n=3). The window below starts after the request returned, and is
# only the wait for the load to be seen: 30 s is 30 x the largest measured load.
CONSOLE_LOAD_VERDICT = 30.0
# Load at launch (the guided relaunch route, `await-load` after a relaunch with a save): the game process start to the loader's
# `event=ready origin=load` line took 27 to 30 s (n=3 launches with a save loaded at launch: m2-20261218-170655 L1C.01 27 s; 20261216-030154
# P3.load and P5.load 30 s each, on the older pack driver). 60 s is 2 x the largest (30 s).
LAUNCH_LOAD_VERDICT = 60.0
# Between status reads. The console load was visible 0.9 to 1.0 s after the call (above); a 2 s poll added up to 2 s to every verdict.
# AgentRepl's status file is a local read, and its own menu pump ticks four times a second (automation: "menu pump ... four calls a second").
VERDICT_POLL = 0.5
# One request of the whole-map dump: 3 dumps of 12 requests of 4 rows each: the slowest request 0.30 s and the header 0.34 to 0.50 s. The bound is the in-game execution budget (default 8 s: a reply cannot take longer) plus 4 s for the exchange, which is
# also what the `--repl-timeout > --budget + 0.5` rule needs; it is not a multiple of the measured time.
DUMP_REQUEST_TIMEOUT = 12.0

# --- the quit (`auto quit`, `hung_quit.quit_game`) -------------------------------------------------------------------------------------------
# The module logs `accepted command=quit` in the same second as the staging, or the next one: all 19 quits of the recorded runs (n=19: 14 same
# second, 5 one second later; the session logs' stamps are whole seconds, so the largest measured is 1 s). 10 s is 10 x that.
MODULE_ACCEPT_TIMEOUT = 10.0
# `result=called` to the process gone: the loader's `exit-hook` line came 0.13 to 0.20 s after the `called` line (n=18 quits whose loader logs hold both
# lines, 13 runs 20261215-225958 to m2-20261218-170937; largest 0.199 s in 20261216-030154), and `auto quit` printed `called-to-exit 0.0 s` (n=6 quits
# of m1-* and m2-* runs; the older pack driver does not print it). 15 s is 75 x the largest.
# A quit of a big game (autosave, teardown) has no sample: the ladder (ACCEPTED_WAIT and later) is not retuned.
MODULE_EXIT_BOUND = 15.0

# --- launch and new game (`launch.watch_game`, `new-game`, `launch-hold`) ----------------------------------------------------------------------
# The launcher started to the game's process being recorded: 4 to 7 s (n=28 launches in 13 runs, `launch_hold.log` timestamps). Warm max 7 s (Steam
# already running); there is no cold-Steam-start sample. Kept wide (120 s, 17 x the warm max) because it only costs time on a failed launch (the wait
# ends the moment the pid appears), while a false timeout loses the run's game pid. `launch.watch_game` logs the launcher-to-pid duration on
# each success, so cold samples accumulate in `launch_hold.log` (owner decision 2026-12-18, on the review of the waits retune).
GAME_WATCH = 120.0
# How long after the manager's reply to `launch` a game may start and still be taken for that launch's own (`saves_guard.judge_game`). Measured:
# launcher to the game's process 4 to 7 s warm (n=28, above) and about 30 s for one cold Steam start; Heroic's start time is NOT measured.
# 60 s is 2 x the cold sample. This window is a timer that can only ever lead to "not proven, ask the owner": past it the saves guard leaves every
# changed file for the owner to decide and the command fails. It never ends a run as a success and never makes the harness write a file.
LAUNCH_ORIGIN = 60.0
# The console reports `context: menu` 9 to 13 s after the launch (n=10), and a quickstart new game answers (`console answers, turn 0`) 16 to
# 22 s after the launch (n=6 new games of m1-* and m2-* runs; the menu to the game 6 to 10 s, n=5 runs that logged both). The new game of the
# older pack driver (P2.new, P4.new, P6.new, P7.new, P1.new) took 21 to 31 s (n=7 steps in 3 runs; 20261216-030154 P2.new 31 s). The menu may
# stay up this long before the quickstart is called not honoured (measured: 10 s at most from the first sighting): 30 s is 3 x. The bound does not restart.
MENU_TO_GAME = 30.0
# Launch to a started new game: 31 s at most (above), 90 s is 2.9 x.
LAUNCH_TO_GAME = 90.0
# Launch with a save loaded at launch to the console showing it (P3.load, P5.load 30 s; L1C.01 27 s: n=3): see LAUNCH_LOAD_VERDICT; 2 x.
LOAD_AT_LAUNCH = 60.0
# A console load of the older pack driver (P4.load 18 s, n=1, the whole step: request, load, read back): 60 s is 3.3 x.
PACK_CONSOLE_LOAD = 60.0

# --- one turn of AI autoplay (`Flow.play_turns`, `replay`) ---------------------------------------------------------------------------
# Unmeasured on a big late game: an early-game turn of the AI-autoplay hand-over is seconds, not minutes (owner, 2026-12-16: "It should not
# take anywhere near this long for a single turn to be played."). A ceiling for a stuck game, never a wait expected to be used.
TURN_WAIT_PER_TURN = 60.0

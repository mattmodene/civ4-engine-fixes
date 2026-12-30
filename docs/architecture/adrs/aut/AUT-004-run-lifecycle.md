# AUT-004: The Run Lifecycle: One Run Folder per Run, the Module's Clean Quit, a Relaunch from the Menu, and a Bounded, Always-FAIL Hung-Quit Escalation

**Status**: Accepted
**Date**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

## Context

CEF-005 decided the permissions of an agent-launched run (items 13 to 19): the module may quit the game cleanly and return to the menu, a quit that hangs has a bounded escalation, and the escalation is a FAIL. It left this record to be written after the spikes that bear on it, so that it records what was observed and what was built, not what was designed. AUT-002 (Decision 3) and AUT-003 (Decision 4) both rely on its quit. This record decides how a run starts, ends a game, reaches a named save from the menu, and what happens when a quit does not finish. The frame, the permission wording and the escalation's numbers are CEF-005's and are cited, not repeated. Evidence labels are those of the [CEF index](../cef/INDEX.md#evidence-labels).

### What was observed

- **The module's quit works from a game and from the menu.** `[observed: loader log]` In spike S11 (2026-12-08, Steam, Caveman2Cosmos, loader and module installed) the module's `quit` command, which calls the game's own `SetDone(true)`, gave `exit-hook ... shutdown=delivered code=0` and `clean-exit marked=1`: 200 ms after the module's `accepted` line from a game, 107 ms and 154 ms from the menu, no save written, no signal. The same result held in the three runs that followed (AUT-002 has the spike record).
- **The loader log tells a clean end from a crash.** A launch of a save whose size the stock game cannot take died during the load, and the launch helper still returned 0, because it judged the launcher's exit, not the game's end (AUT-003, "A launch with no module `quit`"). The loader writes `ledger: clean-exit marked=1` only on a clean end, so its absence in the newest log since the launch is the signal.
- **A game leaves a launcher behind for a while.** `[observed]` After the game process is gone, a wrapper (reaper, pressure-vessel, `wine start`) may still name the exe for some seconds; the harness's game check reports it as `lingering`, and a launch in that window is the very first moment the check cannot see (`games/Civ4/AGENTS.md`, "Running-game safety").
- **No hung quit has been observed.** Every quit of the live runs finished. The escalation below was built from the rule, against a fake process table and a recording stand-in for the one signal call; it has not run in a game, and no real signal has been sent `[gap]`.

## Decision

We will run the lifecycle of an agent-launched run as follows.

1. **A run is one plan and one run folder, and the harness asks for no approval.** CEF-005 item 13 holds the rule and CEF-007 item 9 the real-folder consequence: the harness neither asks for, records nor checks any approval, so there is no `--approval` option and no go-ahead ledger, and the lifecycle code below never asks for one. Whether and when an agent may start a run is outside this repository. The run folder holds every launch, relaunch and `--resume` the run makes; a new plan or a new run folder is a new run. What stays mechanical is the run lock, `run.json`, `run-game.json` (the pid and start time of the game the run launched) and the write-mode stop (CEF-005 item 13).
2. **A game the run launched ends through the module's quit.** `harness/hung_quit.py` stages the module's `quit` through AgentRepl and watches the loader log and the game. This is the call the game's own Exit-to-Desktop confirmation makes, so the other modules receive their shutdown phase (CEF-005 item 14). The quit is sent only to a game proven to be the run's own and alone (CEF-007 item 5); at any other the run stops and leaves it running. Logs are collected before anything is removed. Returning to the main menu is the module's `menu`, for a test about the menu or just before the quit.
3. **A clean end is checked, not assumed.** `civ4-test launch-hold` exits 18, `game ended without a clean exit`, when the newest loader log since the launch lacks `ledger: clean-exit marked=1` (CEF-005 item 16). A crash is therefore an exit code, and a run that needs to go on treats it as a stop.
4. **The module's absence, refusal or disablement is the operator's, and signals nothing.** When the module answers the quit with a result word other than `called`, when its stage fails, when the loader log holds no `module=automation` line once the accept wait has passed, or when there is no loader log at all, the route is `operator` and no ladder ran: the script shows the OPERATOR Exit Game block (through the same channel as every operator block, item 7) and waits on `civ4-test status`. Nothing is signalled, and this is not a FAIL (the quit did not hang; the module was not there to take it). `civ4-test auto quit` then exits 4 (with a note when the game was still up after the wait). A run on a game it did not launch (the attached developer-launched game, CEF-005 item 19, or the owner's own game) is never quit, relaunched or signalled by an agent.
5. **From the main menu a named save is reached by a quit and a relaunch.** This is AUT-002 Decision 3, built as `quit_and_relaunch` in `harness/guided/lifecycle.py`: the quit of decision 2; then a wait until `civ4-test status` shows the game **neither running nor lingering** (never a process-name search; the check's image rule is the authority); then the one launcher, `launch_hold.start_game` (which refuses without a live run lock held by this run's id), with the save copy passed as `/FXSLOAD` at launch. The helper edits no ini and does not wait for the save to load; the caller holds its own ini guard and judges the load with `await-load` (AUT-002 Decision 5). It returns whether the relaunch happened, which route ended the old game and the new pid. Before the old game is asked to quit, the relaunch is announced in the run's record (`run-game.json`), so that the holder of the ini and saves guards (CEF-007 item 5) never sees a moment with nothing outstanding between the two games; an announcement no launch followed is marked refused, and one nothing reports on within the announcer's own limits is a failure (built and tested off-game, not yet run with the real game). The relaunched game is judged by the same rule as the first (CEF-007 item 5), and one that is not proven makes the relaunch a failed one. A relaunch inside the run is part of the same run (decision 1).
6. **A quit that does not finish is escalated in `harness/hung_quit.py`, within CEF-005 item 15 and the `civ4` entry of `re-permissions.json`.** The numbers, the order and the targets are item 15's, not restated: the 120 s wait after the module's own `accepted command=quit` line, 300 s from the request when no such line came, evidence first, SIGTERM, 30 s, SIGKILL. What this record decides is how the build holds them. The ladder refuses, signalling nothing, unless the game is proven to be the run's own and alone (CEF-007 item 5).
   - **The clock keys on the module's line, and only when the module is there.** The wait starts at the `accepted` line, read through `automation_log`, the one parser of those lines, and never at AgentRepl's `auto_taken` receipt, which a refused command also produces. The 300 s case applies only when the loader log shows the module loaded; a log with no module lines is decision 4's operator route, because the harness otherwise cannot tell an absent module from a hung game.
   - **Scope.** The ladder refuses unless the run's record is not an attach record, the run lock is held by this run's id, and `run-game.json` names a game the run launched. It targets that recorded pid only, and calls the one signal function (`SEND`, the module's single `os.kill`) with nothing else: never the wineserver, a launcher, the Steam client or any other process.
   - **Guards, read again before each signal.** The pid's `/proc` start time equals the record (a gone, zombie or reused pid is `gone-before-signal`, no signal); its image is the game's, by the harness's one image rule; `TracerPid` is readable and 0 on the process and on every one of its threads (`/proc/<pid>/task/*/status`, because ptrace attaches per thread and a debugger on a worker thread shows 0 on the leader); no `winedbg` image is alive anywhere (an exact image check, never a text match, so this command line or a shell naming the word is not one); and the process table is readable. Any failure refuses and signals nothing, and the game stays up.
   - **The signal goes through a pidfd, never the pid number.** `os.pidfd_open` is called for the recorded pid before the first guard read, so the descriptor pins the process that held the pid then; the start time and image are read after the open, and the signal is `signal.pidfd_send_signal` sent immediately after the reads, so a pid reused in the meantime cannot be hit (a pidfd of a dead process answers ESRCH). There is no fallback to a signal by pid number: a host without pidfd support (Python 3.9, Linux 5.3) refuses and signals nothing.
   - **Snapshot before the first signal.** A window grab (`civ4-test spike capture`), the loader log and `PythonErr.log` are copied into `hung-quit-<n>/` in the run folder. **There is no memory-snapshot helper in the harness, and the record says so (`[gap]`)**: item 15 lists a memory snapshot and the build does not make one. Reading a running game's memory is a step the owner has not been asked about for this build, so it is left for the owner's call and not built.
   - **The result is always `FAIL`, reason `hung-quit`** whenever the ladder ran, written to `hung-quit-<n>.json` in the run folder, also when a guard refused and when the game survived SIGKILL. It never shortens a test and never turns into a pass. One shared decision, `hung_quit.settle_quit`, serves the three callers (`guided/lifecycle.quit_and_relaunch`, `new_game.end_game`, `auto quit`), and it settles four cases: (a) the ladder ended the game: FAIL, no OPERATOR block (none is needed); (b) the ladder refused to signal, or (c) the game survived SIGKILL: the OPERATOR Exit Game block is shown once, the script waits on `civ4-test status`, and the result is still FAIL `hung-quit`, the ladder's own words in `why`, and never a relaunch; (d) the module absent or refusing, no ladder ran: the block and the wait (decision 4), no FAIL.
   - **The wait before the next launch is decision 5's**: a signalled game can leave its prefix's wineserver to time out and rarely a stale lock, so a relaunch never follows a `hung-quit` whether the ladder signalled, refused or lost to the game, and whatever the operator's exit then does (`quit_and_relaunch` returns the FAIL with `relaunched` False, the ladder's words in `why` and no pid), and the next run waits on `status`. A launcher that still names the exe after the game is gone is waited for up to 120 s and then handed to the operator; it is never signalled.
   - **Only this module signals.** A source scan in the harness's tests fails on any signal, kill or process-stop call in every other file under `harness/`, and on a second call in this one.
7. **Every route that cannot finish ends at the operator, the way a player quits.** The OPERATOR block names the action (Exit Game), the script waits on `civ4-test status` (for `civ4-test auto quit`, at most `--exit-timeout` seconds, default 900) and cleans up through the run's ledger and `profile restore`. A run never reaches the ladder from an operator route, and the operator block is also the fallback after a refused ladder or a game that survived SIGKILL, shown once before the FAIL of decision 6; a block never turns that FAIL into a pass and never allows a relaunch. `civ4-test auto quit` exits 1 for a hung quit (the ladder ran), after the block where one was needed. **Every live OPERATOR block, meaning every block that makes a script wait for the operator, goes through one channel** (`harness/guided/prompts.py`: `operator_banner`, `AckChannel`, `LiveOperator`; the FIX-001 Watcher and the pack-spikes cleanup wait use it too): the block is printed to the session log, a critical desktop notification is sent (its result is written to the log), and the block is recorded in the fixed state file `<output root>/session-run/ack-state.json` with `prompt_state` `open`, set to `answered` when the wait ends, whether by the operator's action, the game's end or the wait's timeout. The still-waiting note reprints the open prompt. Two things are outside the channel: the dry-run plan printing of `harness/guided/runner.py`, which shows what a run would ask and waits for nobody and stays print-only, and the FIX-001 make-save phase A, which prints an info line because the make-save child process owns the banner and the channel entry. `civ4-test watch-prompts` (`harness/watch_prompts.py`) follows that file and `<spikes>/runs/LATEST` (written by the guided drivers on a new run, `--resume` and `--cleanup`) and prints one line per event, `PROMPT-WATCH event=open|answered|stop|fail|end|run ...`; with `--until-run-ends` it exits 0 on `end` and 3 on `stop` or `fail`. **Lesson:** a prompt shown only in the session log was missed by an orchestrator that was not reading it, so a run stalled unseen. Whether the desktop notification is shown over the full-screen game is `[gap]`.
8. **The rule texts describe the build.** CEF-005 item 15 and the AGENTS pages describe the ladder as built. This record and the code are the statement of what was built, and nothing in them widens what the `civ4` entry lists.

## Consequences

### Positive

- A run ends its own game without a person, in 107 to 200 ms in the observed cases, through the game's own exit path, and a crash is an exit code (18) and not a silent pass.
- One run folder holds a whole run, relaunches and `--resume` included, and no harness state has to agree with an approval record.
- The signal call is in one module, behind one seam, guarded on the recorded pid, a debugger's absence and the module's own line, so its reach is auditable by a text scan and by tests that cannot send a real signal.
- A hung quit is visible: a `FAIL` with its reason and an evidence folder, not a wait with no end.

### Negative

- The ladder has never run in a game and no hung quit has been seen, so its timers, the wait for `lingering` to clear and the effect on a Proton prefix are `[gap]` until one does. A real signal test needs a game that will hang, which cannot be arranged on purpose without a hook the module does not have.
- The memory snapshot of item 15 is not made (decision 6). The evidence is a window grab and two logs.
- A game that hangs before the module has loaded gets the operator route, not the ladder, because an absent module cannot be told from a hung game. A hang in that window waits on a person.
- The guards fail closed. A process table that cannot be read, a `TracerPid` that is unreadable or a `winedbg` anywhere on the machine stops the signal, so an unrelated debugger leaves a hung game up and the operator to deal with it.
- The post-gone wait covers a launcher that lingers; it does not cover a wineserver that holds a prefix lock past the game's end, which `status` cannot see.

## Alternatives Considered

### Alternative 1: The operator exits every game, with no escalation
**Description**: the module's quit where it works, the OPERATOR block for any quit that hangs, no signal anywhere.
**Pros**: nothing in the harness can ever kill a process; the rule stays as strict as the owner's first one.
**Cons**: a hung quit stalls an unattended run until a person returns, and the owner relaxed the rule on 2026-12-08 for exactly that case ("We can relax that rule"); CEF-005 item 15 then specified the ladder.
**Rejection Reason**: it is the fallback of this record (decisions 4 and 7) and not the whole of it. The ladder is the bounded step before it for a game the run launched.

### Alternative 2: Signal the game without trying the module's quit first
**Description**: end every game with SIGTERM on a timer.
**Pros**: no dependency on the module, the console or the loader log.
**Cons**: it skips the game's exit hooks, so the loader's clean-exit marker is never written and the other modules get no shutdown phase (CEF-005 item 31); a signal would be routine, not an exception; the run could not tell a crash from its own end.
**Rejection Reason**: item 15 is explicit that the ladder runs only after a clean quit has failed. A signal as a normal ending is the reason the old rule was strict.

### Alternative 3: Find the game by name, with `pgrep` or a process-name search
**Description**: signal whatever process matches `Civ4BeyondSword`.
**Pros**: no recorded state; works after a harness restart.
**Cons**: a pattern that can match the searching shell's own command line reports a game that is not there; the name also matches the launcher chain (reaper, pressure-vessel, `wine start`, `sh -c`) and the owner's own game (`games/Civ4/AGENTS.md`, "Running-game safety").
**Rejection Reason**: the target is the pid the harness recorded at launch (`run-game.json`), checked against its `/proc` start time and image before each signal. A name never selects a target.

### Alternative 4: Never relaunch; always send the operator to load the save
**Description**: at the menu the run stops and the OPERATOR block asks for Load Game.
**Pros**: no relaunch code, no launcher call, nothing to go wrong in a second launch.
**Cons**: the menu is where a run commonly needs a second save (AUT-002), and a person at the keyboard there defeats the automation the run exists for; both halves of the unattended route (the quit and `/FXSLOAD`) were proven.
**Rejection Reason**: the relaunch is the recommended route of AUT-002 Decision 3 and stays inside the run. The operator load remains for an attached game, which is never relaunched.

## Spike and Verification Obligations

- **Met in game (2026-12-08 and 2026-12-14, Steam, Caveman2Cosmos):** the module's quit from a game and from the menu; `/FXSLOAD` at launch; the clean-exit marker read from the loader log; the new game's end through the quit (AUT-003).
- **Met by tests only (no game):** the ladder's timers (120 s, 300 s, 30 s) keyed on the module's `accepted` line and not on the receipt, with an injectable clock; the guards (attach record, run lock, no record, image, start time, `TracerPid`, `winedbg`); the pid-only target; the always-FAIL result and its record; the lifecycle's wait for no `lingering`, its operator fallback and its refusal to relaunch after a hung quit; and the one-module signal rule. Each guard was proven by a mutation that broke it and a test that failed.
- **Met by tests only (no game):** the operator-block channel and the watcher (`tests/harness/test_prompt_channel.py`).
- **Proven-game quit:** the quit of a game proven to be the run's own ran with the real game on Steam on 2026-12-22 (CEF-007 item 5); the relaunch announcement and the refusals have not.
- **Open:** a hung quit in a real game, with a real signal, not yet seen; the memory snapshot of item 15 (decision 6); the wait after a signalled Proton game; the GOG build; and the `quit_and_relaunch` helper in a live `Flow.load_named`.
- Accepted by the owner on 2026-12-15.

## References

- Depends on [CEF-005: The Agent-Automation Module: Absent from the Owner's Play Profile, Released Only as a Separate Developer Package](../cef/CEF-005-agent-automation-module-separate-developer-package.md) (items 12 to 19, 31; item 13 the run, item 14 the quit, item 15 the escalation).
- Depends on [CEF-007: The Harness Applies Manager Profiles and Installs Nothing](../cef/CEF-007-harness-applies-manager-profiles-and-installs-nothing.md) (item 9, the real folder; the run folder and `profile restore`).
- Related to [AUT-002: Loading a Named Save](./AUT-002-loading-a-named-save.md) (Decision 3, the relaunch from the menu; the S11 quit evidence).
- Related to [AUT-003: The Unattended New Game](./AUT-003-unattended-new-game.md) (Decision 4, the quit; the launch with no clean exit).
- Related to [AUT-001: The Menu Console Pump](./AUT-001-menu-console-pump-driven-from-the-loader-tick.md) (the console the quit command travels through).
- The `civ4` entry of the project's reverse-engineering permissions, which lists launching, signalling and attaching to the game; the owner's words are in its source.

## Metadata

- **Owner**: Project maintainer
- **Approved By**: Matt Modene (the maintainer), 2026-12-15 ("Thanks! Everything's approved.")

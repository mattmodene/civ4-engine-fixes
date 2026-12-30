# Pak Memory-Mapping Trace Plan (FIX-003 item 1), Black Box First

**Purpose**: The plan for the root-cause trace that FIX-003 item 1 calls for: why the six large art-archive views stay mapped when the engine's `DisablePAKMemoryMapping` flag is set. It fixes the phases, what each observes, which hypothesis each can confirm or kill, what is restored after each game run, and the planning checkpoint after phase 2 that decides whether phase 3 (reading the executable's pak-loading code) is needed. Scheduled by the owner on 2026-12-17. This plan cites FIX-003 as it stood before FIX-004 superseded it; the record now in the repository is shorter.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Status and scope

**2026-12-28:** phases 1 and 2 have run, and the checkpoint after phase 2 chose phase 3 in form (a) ([findings](./pak-mapping-trace-findings.md)). The statement below that nothing has been run is that of 2026-12-17.

**2026-12-26:** phase 0 has been done ([findings](./pak-mapping-trace-findings.md)), and the [tooling design](./pak-mapping-trace-tooling-design.md) now governs how phases 1 and 2 are run. Where the two differ (order of the flag values, no control key, when snapshots are taken, the log filter as a separate package, what leads to phase 2 or the checkpoint), follow the design; its section 7 lists each difference. The text below is the plan as scheduled on 2026-12-17.

Nothing here has been run. This document is the plan, not a finding; the findings notes it calls for are written as each phase completes and are labelled with the project's evidence labels (see the [project hub](./architecture/adrs/cef/INDEX.md#evidence-labels)).

- **What it decides nothing about.** FIX-003's decision stands: no module is written until the root cause is known. This plan only carries out item 1 of that record, in an observation-first order.
- **Permission relied on: entry `civ4` in the owner's reverse-engineering permission list, for every phase (0 to 3).** The entry allows the operation, includes vendor binaries among its categories, and cites the owner's statement of 2026-11-28 approving the reading of the game's pak-loading code. Phases 0 to 2 observe: they list files, read files the game itself writes, observe the running game's own process table and read a log the compatibility layer writes (observation of the running process, well within the entry). Phase 3 may read the executable's pak-loading code under the same entry; it needs no separate owner permission. Nothing here touches the Steam client, which is a frozen deny entry.
- **Limits that hold in every phase.**
  - **The protection limit is absolute.** Never unpack, strip or bypass SteamStub or any other protection (no Steamless), and never do anything that requires one to be defeated. Code is read only from a form of the game's executable that can be obtained without defeating any protection, in the way the existing reads recorded in FIX-003 and CML-002 (civ4-mod-loader) were made. If no such form is available, the phase stops and reports; it does not look for another route.
  - Never attach a debugger, and never run a tool that sets a tracer on the game (the harness's hung-quit guard refuses on a tracer).
  - No byte of any binary or dump is committed. Facts derived from a binary are labelled as such (`[binary: <build>]`, never `[documented]`) and published only in hashed form: a mask plus a hash per byte window (CML-002); raw bytes stay local and git-ignored, outside every repository.
- **Game runs need the owner's permission in the session.** Every launch of the game, in every phase, needs the owner's permission given in that session (the container's rule for a game test run): a run takes over the display, so an agent never starts one on its own authority; the permission does not carry to the next session, and a subagent's report is not that permission. Each run is followed by the restore steps below.

## What is known and what is not

Known when this was planned: the engine code reads the flag and passes a skip bit to its open routine for archive paths; on the owner's Linux and Proton setup, with the flag set to 1 in the one ini the game reads there, all six large file-backed views stayed (one of 316 MB, three of 256 MB, one of 112 MB, one of 19 MB, from the process's own mapping table). Nothing else is known: no log, mapping capture or ini copy for that test exists, so the first task is to produce them.

## Hypotheses and where each leads

| Hypothesis | What it predicts | If confirmed, it leads to |
|---|---|---|
| **H1.** The six large archives are opened by a path or in a mode that does not meet the engine's skip condition `[inferred]` | The flag byte is 1, the ordinary archive opens skip mapping, but the six go through another caller or a mode without the skip bit | A hook at the specific open path (a loader detour with hashed windows, a module classified under CEF-002 item 4) or a patch at that caller; FIX-003 revised (item 5). Finding the site needs phase 3 |
| **H2.** An ini-read quirk under Proton: the wrong ini file, the wrong section, or a case-rewrite on exit `[inferred]` | The flag byte never becomes 1: a control key with a visible effect, written the same way, also fails, or the ini the game reads is not the one that was edited | A configuration instruction (documentation or a manager profile setting); no loader module; FIX-003 superseded by a note. The cheapest outcome |
| **H3.** The ini is read after the large archives are already mapped `[inferred]` | The six open and mapping calls precede the ini read in file-open order | A fix needing the loader's earliest safe point (HOST-001, HOST-002 in civ4-mod-loader): write the flag before the first archive open. If the archives map before even the loader's core can act, an earlier write point is a loader change and a separate record |
| **H4 (open).** The six views are not made by the engine's pak mapper at all (another subsystem, or the compatibility layer maps the same files regardless) `[gap]` | The ordinary archives skip mapping and the six do not, with the same open flags | As H1: a hook or patch at the real site, or the conclusion that the lever does not exist |

## Phases

**Phase 0, no game run (desk check).**
- List the art archives under the game's asset folder with their sizes and match them to the six recorded mapping sizes: this names the six files `[observed]`.
- Read the owner's `CivilizationIV.ini` and its backup as files the game writes: where `DisablePAKMemoryMapping` sits (section, case), which ini under the Proton prefix is the one the game reads (compare modification times), whether the game rewrote it. Settles H2's "wrong file or section" half at near-zero cost.
- Output: a findings note, no data copied; conclusions only.

**Phase 1, one owner-present run, flag 0 then 1, through the test harness.**
- Through the harness's `launch-hold` with the ini guard (`--ini-set CONFIG.DisablePAKMemoryMapping=1`, and a control run with 0), under a `purpose=test` profile, plus a **control key with a visible effect** in the same section written the same way (the harness already sets `HidePythonExceptions`, whose effect shows in the Python error log). The control separates H2 (the ini is not read, or the wrong one) from H1, H3 and H4 (read, but not honoured for these archives).
- Observation: a snapshot of the game's own mapping table (the process's `maps` file under `/proc`, the pid taken from `civ4-test status`, never `pgrep -f`) at the main menu and again after loading a save; count and sizes of file-backed archive views. Reading a process's own mapping table is observation and sets no tracer. **New harness work:** a verb that records this snapshot to the run folder and counts the archive views (task T09-1 of the plan below).
- Output: labelled findings (`[observed]`) in a notes file; the raw snapshots stay in the run folder outside every repository.

**Phase 2, one owner-present run with the compatibility layer's own log (only if phase 1 does not settle it).**
- Order and flags of the ini open versus each archive open and mapping creation, from the log Wine writes when asked to log file and section calls. This reads no executable bytes; it records what the compatibility layer saw the process do. It is observation of the running process, within entry `civ4`, and needs no separate confirmation. It needs a launch-option edit (an environment setting for the layer's debug channel), which the container requires to **prompt the owner with clear information** and to be put back afterwards, with the value recorded verbatim before and after in the findings note.
- A filter script (new, offline-testable on synthetic input) orders the ini open, archive opens and section creations from the log; output outside every repository, conclusions only in the repository.
- Discriminates H3 (ini read after the six maps) from H1 (the six use a different open kind than the others).

**Decision gate and planning checkpoint (after phase 2, or after phase 1 if it settles the matter).**
- H2 established: stop; revise FIX-003 to a configuration instruction (superseded by a note), no module.
- H3 established: stop; revise FIX-003 to the loader earliest-phase need.
- H1, H4 or unresolved: **checkpoint: is phase 3 needed, given the evidence?** The sprint's orchestrator decides, from the evidence of phases 0 to 2 and recorded in the findings note. It is a planning decision, not an owner permission: entry `civ4` already covers phase 3. If the evidence already locates the cause, phase 3 is skipped; if phase 3 cannot proceed within the limits (no form of the executable obtainable without defeating protection), it stops and reports, and FIX-003 stays deferred with the new findings recorded.

**Phase 3, only if the checkpoint finds it needed; reads the executable's pak-loading code or instruments in process.** Permission: entry `civ4`, as for every phase.
- (a) Read the caller chain of the archive-open function in a form of the game's executable that can be obtained without defeating any protection, held outside every repository, to find why the six bypass the skip condition. If no such form is available, this step stops and reports. Facts are labelled `[binary: <build>]`; byte patterns are published only as hashed windows (CML-002).
- (b) Or a loader **test module** logging each archive open's arguments and timing at the import-slot boundary (the test-build-only pattern: never in the release module list, never staged for play, a `kind=test` stage run through a `purpose=test` profile). It reads no bytes; the orchestrator chooses between (a) and (b) from the evidence, and any run of (b) needs the owner's permission in that session like every game run.

## Restored after every game run

1. The game ended through the automation module's `menu` and `quit` (or the operator's Exit Game block), and `civ4-test status` shows no game and no lingering process. Never signalled by hand; the harness's hung-quit rule applies and a hung quit is a FAIL.
2. The ini is returned to its pre-run bytes from the run's own timestamped backup (taken before any edit; the plain `.bak` is not that backup, because the game rewrites it at every launch), through the harness's ini guard, hash-checked; the added `DisablePAKMemoryMapping` line and the control key are removed with it.
3. The test profile `test-<runid>` is ended with `civ4-test profile restore --run-dir DIR`, which re-applies the profile that was applied before the run; the same command recovers a run that did not finish.
4. Any launch option edited for phase 2 is put back to its prior value, with the owner's prompt, and the before and after values are recorded in the findings note.
5. Logs and snapshots stay in the run folder outside every repository; the repository receives only labelled conclusions, never captured data or bytes.

## What each outcome writes back

FIX-003 is revised or superseded by the verdict task, with the owner's review before any graph mark changes. The graph marks (fix-003.1 not yet implemented; fix-003.2 to .5 intentional) stay as they are until then; fix-003.1 changes only when item 1 is done.

## Tasks (civ4-engine-fixes)

| ID | Task | Needs |
|---|---|---|
| T09-1 | Observation tooling: the mapping-table snapshot verb, and the filter script for the compatibility layer's log; offline tests on synthetic inputs; no game run | nothing |
| T09-2 | Phase 0 desk check and its findings note | nothing |
| T09-3 | Phase 1 owner-present run (flag 0 and 1, control key) and findings | T09-1, T09-2, the owner's permission in session |
| T09-4 | Phase 2 owner-present run (compatibility-layer log), only if phase 1 leaves H1, H3 or H4 open | T09-1, T09-3, the owner's permission in session |
| T09-5 | Verdict: name the hypothesis that holds (or none), revise or supersede FIX-003, review with the owner before changing graph marks, record the phase-3 checkpoint decision | T09-3 (and T09-4 if run) |
| T09-6 | Phase 3, only if the planning checkpoint after phase 2 finds it needed | the checkpoint decision, entry `civ4`, and (for a game run) the owner's permission in session |

T09-1 and T09-2 need no game and no owner session and are the first work of the sprint. The sprint runs alongside the loader work of milestone M2 of the Great Projects delivery plan in civ4-great-projects; the owner-present sessions of T09-3 and T09-4 compete with the other owner-present game runs of that period, so they are booked when a session is free and the owner's permission is given in it.

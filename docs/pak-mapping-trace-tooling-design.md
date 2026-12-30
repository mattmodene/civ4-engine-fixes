# Pak Memory-Mapping Trace: Observation Tooling and Live-Run Protocol

**Purpose**: The design of the observation tools and the phase 1 and phase 2 run protocols that the [pak mapping trace plan](./pak-mapping-trace-plan.md) calls for under [FIX-003](./architecture/adrs/fix/FIX-003-pak-memory-mapping-lever-deferred.md) item 1, with the decision table that turns observations into a verdict. The tools of section 2 are built (`harness/pak_trace.py`) and tested offline.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

**Status, 2026-12-28:** phases 1 and 2 have run once each. Results, rows R1, W1, S2 and Q7, and the checkpoint decision are in the [findings note](./pak-mapping-trace-findings.md). The protocols below are kept as they were run.

## 1. Facts this design rests on

The [findings note](./pak-mapping-trace-findings.md), section "Phase 0: desk check", is the authority on the archives, the flag, the ini and the start-up write. What the design takes from it:

- The six mapped archives are all the archives of the configuration (one base game, five mod), one view each, `r-xp`, shown at their real location ("The archives").
- The key is in `[CONFIG]` in lower case with value `0` ("The flag and the ini").
- The game writes its ini anew during start-up, as a new file; that the old file is renamed to `.bak` first is `[inferred]` there. In the one observed session the `.bak` changed about 2.6 s and the new ini was written about 10.5 s after the process started.

Besides that note:

| Fact | Label |
|---|---|
| The engine reads the key from `[CONFIG]`; with the byte set, `.FPK` paths are opened with a flag that skips mapping | `[binary]`, FIX-003 as then written |
| `[CONFIG] quickstart = 1`, written by the harness's ini editor into this profile, was honoured by the game. It shows that this file and section are read; this key's own parse is a `[gap]` | `[observed]`, CEF-005 item 20 and CEF-007 item 5 |

Because all the mapped archives are the six, there is no "ordinary archive" to compare them with.

Task ids are those of the trace plan (T09-1 to T09-6).

## 2. Tools

One new module, `harness/pak_trace.py`, with a `main(argv) -> int`, wired as `spike` subcommands in the way `await-load` and `quick-slot` are (`spike.py`, `main`; `civ4-test`, the `spike)` case list and the two usage texts). A new verb is also added to `_KNOWN_SPIKE` in `tests/harness/fake_proc.py`: a test holds that set equal to the dispatcher's labels.

**Two work packages.** The first is the snapshot, the watch and the guard fix (2.1, 2.3). The second is the format probe and the log filter (2.2).

**Build order:** the first package, the second package (its probe first), one review and one full gate over both, then phase 1. Both are committed before phase 1, because 3.1 step 4 needs clean trees. The owner decided on 2026-12-26 that the second package is built before the first live session, so that phases 1 and 2 can run in one sitting (3.6); this replaces their decision of 2026-12-23 to build it only if phase 2 is chosen. Phase 2's live run stays conditional on section 5.

### 2.1 `civ4-test spike pak-maps --run-dir DIR --label LABEL`

`LABEL` matches `[a-z0-9-]+`. Read only towards the game: it reads `/proc` files and two ini files, sends nothing to the game, signals nothing and sets no tracer.

**Finding the process.** All of these, in order:

1. `profile_run.Run.load(run_dir)` and `profile_run.check_lock_is_ours(run)`: the run is the live one.
2. `common.game_state()`: the reviewed detector over `common.PROC_ROOT` (the loader's vendored `game_process.game_state`, the one `civ4-test status` uses). No name search of any other kind.
3. `own_game.standing(run_dir)` must answer `own`. It takes the pid and `/proc` start time from the run's `run-game.json` (`run_record.read_game`, which hands out only a game judged to be the launch's) and refuses every other game.

**Refusals** (one line `pak-maps: <word>: <reason>`, nothing written, exit 4):

| Word | When |
|---|---|
| `no-game` | The detector reports `absent`, or `standing` answers `no-game` after the detector said running (the game ended in between) |
| `lingering` | The detector reports `lingering` (check this before `standing`, which reads it as no game) |
| `launch-not-finished` | `standing` answers `waiting` |
| `not-own-game` | `standing` answers `foreign`: a game the run did not start, a second game, or an unreadable process table. Print `own_game.next_steps(run_dir)` |
| `not-our-run` | The run lock is not this run's, or the run folder is not a profile run |
| `exists` | Any output file of this label exists: `<label>.maps.txt`, `<label>.json`, `<label>.maps.unstable.txt` or `<label>.watch.json`. Files are created exclusively and never overwritten, so a repeat takes a new label (3.2) |
| `manager` | The manager or its status fails, or names no documents folder: `profile_run.RunError`, `launch_hold.Stop` or a manager error. Print the error's own text; exit with its own code where it has one |

`pak_trace.main` maps every one of these itself: `spike.py` hands the arguments over before its own error handling, so an exception that leaves `main` is a traceback.

**Reading.** Read `PROC_ROOT/<pid>/maps` whole, then again. The two reads must agree on the set of archive lines (address range, offset, device, inode), must each be non-empty and end in a newline, and must each hold a line whose basename, lower-cased, is `civ4beyondsword.exe` (proof that the right process was read). Retry up to 5 pairs, 1 s apart. After the last read, `standing` is asked again and must name the same pid and start time.

| Failure | Result |
|---|---|
| Empty or unreadable `maps`, no exe line, or a truncated or unparseable line | `read-failed`, exit 5, nothing written |
| Archive lines still differ after 5 pairs | `unstable`, exit 5, the last read kept as `<label>.maps.unstable.txt` |
| The pid or start time changed, or the game ended, during the read | `game-changed`, exit 4, nothing written |

**Archive views.** A line is an archive line when its path field (everything after the inode, leading spaces stripped, a trailing ` (deleted)` removed and remembered) has a basename that ends in `.fpk`, compared case-insensitively. Lines are grouped by (device, inode), so one archive mapped as several segments, adjacent or not, counts once, and a renamed file keeps its identity. For each group record: `name` (basename as spelled), `name_key` (case-folded), `dev`, `inode`, `segments` (address range, permissions, offset), `views` (segments at offset 0), `bytes` (sum of segment lengths), `deleted`, and `file_bytes` (from `stat` of the path, only when its inode matches; else null). A file the game reads into anonymous memory is not listed.

**Address space.** From the same `maps` text: `below_4g_bytes`, the sum over all lines of the part of each range below 4 GiB, and `below_4g_accessible_bytes`, the same without lines whose permissions start `---`. Both are compared (5.2): a compatibility layer may hold address ranges reserved whether or not a file is mapped into them, which only the second sum leaves out, and it can also hide ranges the game itself reserved `[inferred]`. `VmSize`, `VmPeak`, `VmRSS` from `PROC_ROOT/<pid>/status` are recorded (null when absent) and decide nothing: the value covers memory above 4 GiB too. Also record `other_large`: every file-backed group of at least 16 MiB that is not an archive (name and bytes).

**Ini evidence.** Find the ini from the manager's status (`profile_run.run_manager`, `profile_run.status_of`, `launch_hold.ini_path`, as `launch-hold --profile-listing` does). For the ini and for `<ini name>.bak` beside it record: `present`, `dev`, `inode`, `mtime_ns`, `ctime_ns`, `sha256`, and the `[CONFIG]` values of `disablepakmemorymapping`, `autosaveinterval`, `hidepythonexceptions`, `quickstart` (key match case-insensitive). Read each file once, and take `stat` from the same open file. An absent file is a recorded state, not an error.

**Output**, in `<run dir>/pak-maps/` (the run folder is outside every repository). Every file is published whole and never over another: a temporary sibling, then `os.link`, as `row_census.publish_new` does. The `.json` is published last, so a label with a `.json` is complete:

- `<label>.maps.txt`: the second read of `maps`, unchanged.
- `<label>.json`: `schema` `civ4-pak-maps`, `version` 1, `label`, `run_id`, `pid`, `pid_start`, `launched_epoch` (from `run-game.json`), `taken_epoch`, `archives` (sorted by `name_key`), `other_large`, `memory` (with the two below-4 GiB sums), `ini`, `ini_bak`.

Standard output, one line: `pak-maps: label=<l> archives=<n> bytes=<total> below4g=<accessible> ini_flag=<v> bak_flag=<v> bak_is_launch=<yes|no> names=<name:bytes,...>`. Exit codes: 0 written, 2 usage, 4 refused, 5 read or write failure.

`bak_is_launch` is `yes` when the `.bak` looks like the file this launch started with: its `[CONFIG]` holds `autosaveinterval = 0` and `hidepythonexceptions = 1` (the guard's edits; the owner's values differ) and its `ctime_ns` is not before `launched_epoch`. Its `mtime` is not used: a renamed file keeps the time of the guard's edit, which is before the launch. This is the fallback test; when the watch's inode test is usable (defined below), that test replaces it.

#### `--watch`: when the archive views appear

`civ4-test spike pak-maps --run-dir DIR --label LABEL --watch [--appear-timeout 900]`

It is started just **before** `launch-hold`, waits for the game and samples until the game has gone. It reads the same things as a snapshot and no more.

- **Start.** It checks the run lock and the label, takes the watch lock (below), refuses `game-already-up` (exit 4) when the detector does not report `absent`, and finds the ini through the manager. Only then does it print one flushed line, `pak-maps: watching label=<l>`. `launch-hold` is started after that line, so a watch that cannot run is known before a launch is spent, and the two never ask the manager at the same time.
- **Appear timeout.** 900 s from that line. `launch-hold` first copies and hashes the whole `Saves` folder, then calls the manager, then waits up to 120 s for the game. The watch ends early with `no-game` when an entry of `run_record.launches(run_dir)` whose `since` is not before the watch's start becomes `failed` or `refused`.
- **Beside `launch-hold`.** The watch takes none of the harness's locks. It reads `run.lock` and `run-game.json`, which their writers replace whole. It installs no signal handler: it publishes one file, once, at its end, so interrupted at any moment it leaves no partial result (at most a hidden temporary file).
- **One watch at a time.** A `launch-hold` that stops before it asks for a launch records nothing the watch could see, so that watch keeps waiting and would take a later launch's game for its own. The watch therefore holds an exclusive `flock` on `<run dir>/pak-maps/watch.lock` for as long as it lives, and refuses `watch-running` (exit 4) while another holds it. A dead process holds no lock.
- **Pid.** `own_game.standing` answers `waiting` until the launch is recorded and judged, so the watch does not wait for it. It takes the one game of `common.games_up()` (the detector) whose start time (`run_lock.pid_start_epoch`) is not before the watch's own start, and holds its samples in memory. At the end it requires `run_record.read_game(run_dir)` to hand out a proven record with that pid and start time, after `check_lock_is_ours`; while it answers None (not finished) it is asked again once a second for up to 60 s. Otherwise, or when it raises, the watch writes nothing (`not-own-game`). It must therefore have ended before `profile restore`, which releases the lock. No sample of a game that is not the run's is ever stored.
- **Sampling.** The process table is scanned once a second. `maps` of the tracked pid is read every 0.2 s for the first 120 s of the process, then every 2 s, and each sample checks that the pid still has the same start time. **Two scans in a row** that show more than one game discard everything (`not-own-game`); a single one is counted (`double_sightings`). An unreadable or partial `maps` is skipped and counted. A scan that cannot read the process table (`games_up` answers `[(0, None)]`) is skipped and counted (`scans_unreadable`): it is neither a second game nor the end of this one. **The game has gone** when a readable scan does not list the tracked pid with its start time, or `/proc/<pid>/stat` of it is absent or has another start time. `stat` of the ini and the `.bak` is taken at each sample; content is read only when the inode, `mtime_ns` or `ctime_ns` changed. Only changes are kept.
- **Output**, `<label>.watch.json`: `schema` `civ4-pak-watch`, `version` 1, `pid`, `pid_start`, `process_start_epoch`, `samples_total`, `first_sample_delay` (seconds from the process's start to the first good `maps` sample), `longest_gap_startup` and `longest_gap_later` (the longest time between two good samples in the first 120 s, and after it), `samples_skipped`, `scans_unreadable`, `double_sightings`, `ini_at_start`, `ini_changes` (time seen, which file, the record of "Ini evidence", absent included), `archive_events` (per archive: `last_absent`, `first_seen`, `last_seen`), `ini_renamed_epoch`, `ini_written_epoch`, `bak_inode_is_start`, `order`.
- `ini_at_start` is the ini at the first sample of the game, and only if it holds the guard's two edits (else null).
- `bak_inode_is_start` is true when a later `.bak` has the inode of `ini_at_start`: direct proof that the game handled the guard's edited file, with no assumption about `ctime`. It is false when `ini_at_start` is known and a `.bak` that changed during the watch has another inode, and null in every other case.
- `ini_renamed_epoch` is the `ctime_ns` of that `.bak` when first seen (else null). `ini_written_epoch` is the `mtime_ns` of the first version of the ini that differs from `ini_at_start` and holds the flag key, so not an empty or half-written file (else null).
- `order`, per archive: `after-write` when a sample taken at least 0.1 s after `ini_written_epoch` did not yet hold the view; else `between` when a sample at least 0.1 s after `ini_renamed_epoch` did not yet hold it; else `before-rename` (not shown to come after the rename; a view present at the first sample is this).

**Usable** has two meanings, used by name below:

| Name | Condition |
|---|---|
| Inode test usable | The watch exited 0 and `bak_inode_is_start` is not null |
| View history usable | The watch exited 0, `first_sample_delay` is at most 3 s, `longest_gap_startup` at most 2 s and `longest_gap_later` at most 10 s |

The three limits are choices, not measurements `[inferred]`: in the one observed session the game's first ini change came about 2.6 s after its start. Report the measured values with the verdict, and `samples_skipped` beside them: the gaps lie between good samples, so samples that failed after the last good one show only in that count. A view shorter than the gaps can still be missed.

Standard output at the end, one line: `pak-maps: watch label=<l> samples=<n> archives=<n> bak_inode_is_start=<yes|no|null> order=<name:order,...>`.

Exit codes: 0 written (the game ended and was the run's); 2 usage; 4 refused: `game-already-up`, `watch-running`, `manager`, `no-game` (none within `--appear-timeout`, or the launch failed), `no-sample` (the game ended before the first `maps` sample), `not-own-game`, `not-our-run`, `exists`; 5 write failure.

**What it can prove.** The key's read is not observed, and neither file event is it. Renaming a file opens it (`[inferred]`), so the game first handled the ini no later than the rename, and views that appear after the rename came after that. This leaves H3 "unlikely, not excluded". The rename is an upper bound on the first handling, not the first handling, and handling the file is not setting the byte. A view not shown to come after the rename proves nothing either way. **Cost:** one background command, a process scan once a second and a read of `maps` five times a second during start-up; the perturbation is taken as negligible `[inferred]`.

### 2.2 Second work package: `civ4-test spike pak-log --log FILE --maps LABEL.json --ini-path PATH --out FILE`

Offline: reads files, writes one JSON file (exclusive create, refused inside a git work tree). It never looks at the game. Add it to `_OFFLINE_SPIKE` in `tests/harness/fake_proc.py`.

#### Wine channels and launch environment

| Statement | Label |
|---|---|
| With `PROTON_LOG` set non-zero, Proton uses `WINEDEBUG` as given (it only sets a default when unset), appends the `PROTON_LOG` value only when it is not `1`, writes `steam-<SteamGameId>.log` in `PROTON_LOG_DIR` (default the home folder), deletes the previous file of that name first, and writes an `Effective WINEDEBUG:` header line | `[observed]`, 2026-12-23, the `proton` script of GE-Proton11-11 (`setup_logging` and the environment block before it) |
| The header also dumps environment variables and paths, so the log holds personal data | `[observed]`, same script. The log never enters a repository |

Starting channel set: `WINEDEBUG=-all,+timestamp,+pid,+tid,+loaddll,+file,+virtual` with `PROTON_LOG=1`.

#### Format probe: a gate with its own result

The line formats are not known. The filter's event rules are written only after the probe has reported them.

| # | Assumption, unverified | How to verify |
|---|---|---|
| A1 | A trace line reads `<timestamp>:<pid>:<tid>:trace:<channel>:<function> <arguments>` | Probe |
| A2 | `+file` shows each file open with its path (a Windows or `\??\` form) | Probe |
| A3 | `+virtual` shows each section view being mapped with its base address and size | Probe |
| A4 | Those two channels show the handles that tie an open to a section and a section to a view. If not, `+server` does (much larger log) | Probe; add `+server` only if needed |
| A5 | Long paths are not truncated | Probe with a path at least as long as the longest archive path |
| A6 | A thread's lines appear in the order it made the calls; lines of different threads may interleave, at times inside a line | Accepted; broken lines count as unparsed |
| A7 | `+virtual` shows a view being unmapped, with its base address | Probe. If not, `unmap_line` is null and whether a view persists is told by the snapshot alone; phase 2 still runs |

The probe is a small test program, built with the repository's pinned toolchain under `build/`, not named like the game. It opens a file called `CivilizationIV.ini` by full path, by short (8.3) name and by relative path, reads it, maps a long-named `x.FPK` (`CreateFileA`, `CreateFileMappingA` with `PAGE_READONLY`, `MapViewOfFile`), prints the view address, unmaps the view, and closes the handles. It runs under the installed Proton build's `wine` in a throwaway prefix under `build/` (as the Wine test targets do, with Steam and Proton variables stripped) with each candidate channel set. The line forms from that output become the test fixtures (local paths replaced by invented ones). If that `wine` will not run outside its runtime, use the system Wine, label the forms so, and treat the first real log as the check. The probe's output names the Wine or Proton build it ran under; keep that with the fixtures.

**Probe result (2026-12-28).** A2 and A3 hold, so the filter is built. A4 and A7 need `+server`: phase 2's channel set is `-all,+timestamp,+pid,+tid,+loaddll,+file,+virtual,+server`, `pak-log` asks for all of it in the header, and 4.2 uses it. Wine also forms short names as `CIVI~xxx.INI`, which the filter takes for the short form too. The table of results is in [tests/pak-probe/INDEX.md](../tests/pak-probe/INDEX.md).

**If the probe contradicts A2 or A3**, a phase 2 log could not be read. Then:

- The filter is not written. The second package is the probe, its report and nothing else, and the review and gate cover the first package and that.
- Phase 1 runs as designed: it uses nothing of the second package.
- There is no phase 2 run. An outcome that section 5 sends to phase 2 goes to the checkpoint instead (5.7), and the permission ask names phase 1 only.

**If the log of the live run names another build than the probe's**, run the probe again under that build before reading the log. When its line forms differ, correct the filter and its fixtures and read the kept log again (4.5); this needs no launch.

#### Parsing

The parser streams the file (never loads it whole) and produces these events, each with its line number, Windows pid and tid: `open(path, handle?)`, `section(file_handle?, section_handle?)`, `view(base, size, section_handle?)`, `unmap(base)`, `close(handle)`. An entry line and its result line are paired per (pid, tid).

**Which process.** The game's Windows pid is the pid on the line that loads `Civ4BeyondSword.exe` (`loaddll`), else the pid of the views at the snapshot addresses. Events of other pids are ignored, except opens of an ini as below, which are all reported with their pid.

A failed open is not an event, also when only Wine's `warn` line `NtCreateFile L"..." not found (status)` tells it.

**Which ini.** An open is an ini open when its basename, lower-cased, is `civilizationiv.ini` or its short form (`civili~<n>.ini`). Each logged path is resolved inside the prefix that holds `--ini-path` (`C:` is `drive_c`, other drives through `dosdevices`, components matched without regard to case, links followed; a user folder may hold a second link to `Documents`). Compare file identity with `--ini-path`, not text. A relative, short or unresolvable path is `unresolved`. `ini_open` is one of:

| `ini_open` | Meaning |
|---|---|
| `edited` | An open by the game resolves to the file at `--ini-path` |
| `other-file` | None does, at least one resolves to a different existing file, and none is unresolved |
| `unresolved` | None resolves to the edited file and at least one is unresolved |
| `none` | No ini open seen |

**Tying a view to an archive.** Primary, and independent of handles: the snapshot (`--maps`, taken from the same process) gives each archive segment's base address. The persisting view of a segment is the **last** `view` event of the game pid at that base. Secondary, when the lines carry handles (A4): one handle table per process, `close` removes the entry so a reused handle takes its new meaning. A disagreement between the two is reported as `link_conflict`.

**Every archive view, not only the persisting ones.** `views` lists each view of a `.fpk` file by the game pid: archive, base, size, view line, `unmap_line` (or null) and `persists` (the snapshot has the segment, and this is the last view at that base). A view whose base the snapshot does not have can be tied only through its handles. A view of at least 16 MiB that can be tied to no file is listed with a null archive and counted in `views_untied`; size alone is not used, because several archives round to the same length.

**Lines it cannot parse** are counted. A line that contains `.fpk`, `civilizationiv`, `civili~` or one of the mapping function names (case-insensitive) and matched no rule is *relevant*: the first 200 are copied into the output, which stays outside every repository. A torn line is counted, and is also relevant when it could hide an ini open, an archive open or a view. Where another writer's line starts inside a line, the later piece is read as its own line and the piece before it is counted.

**Order.** `ini_first_open` is the first open of the edited file by the game pid; `ini_first_read` the first read on that handle, if the lines show it. The **deciding view** of an archive is its persisting view, or its last view when none persists. `order` is one of:

| `order` | Meaning |
|---|---|
| `ini-first` | Every deciding view comes after `ini_first_open` |
| `maps-first` | Every deciding view comes before `ini_first_open`, **and** there is no `unresolved` ini path and no relevant unparsed line before the first view (either could be an earlier ini open the parser missed) |
| `mixed` | Some before, some after, **and** there is no `unresolved` ini open and no relevant unparsed line before the first view (the same reason as for `maps-first`) |
| `no-views` | The snapshot lists no archive, `views` is empty and the log shows no section on a `.fpk` file |
| `incomplete` | No `Effective WINEDEBUG` header with the wanted channels; `ini_open` is `unresolved` or `none`; any snapshot base with no `view` event; a `link_conflict`; a `maps-first` or `mixed` whose condition fails; the header has the channels and the log has no server reply line (`+server` did not reach it, so no unmap and no handle would show); a section on a `.fpk` file with no `view` event; or `views_untied` above 0 |

With `ini_open = other-file` there is no first open of the edited file, so `order` is null unless one of the `incomplete` causes applies.

A torn line can drop a view that does not last to the snapshot, or a view's `unmap_line`, and leave the result complete. It is counted in `unparsed` but not always listed in `unparsed_relevant`, so check both before relying on rows Q8 and Q9 or on the view history. Two cases are not seen at all: a line run into another is split only when the second writer's prefix survived up to its `(` (server) or message class (client), and a torn `unmap_view` or `close_handle` reply that still reads as a status word is ignored uncounted.

Output: `schema` `civ4-pak-log`, `version` 1, the header line, `game_pid`, `ini_open`, `ini_opens`, `ini_first_read`, `archives` (name, first open line, deciding view line, `persists`, open and protection arguments as logged), `views`, `views_untied`, `link_conflict`, `order`, `incomplete` (the causes, empty when complete), `lines_total`, `events`, `unparsed`, `unparsed_relevant`. Exit codes: 0 complete, 1 `incomplete` (the JSON is still written), 2 usage, 5 file error.

#### Volume and timing

Phase 2 is one launch that stops at the cold main menu and loads no save; `-all` precedes the wanted channels. **Measured** on the live run of 2026-12-28 (GE-Proton11-11, Caveman2Cosmos, to the menu, the set with `+server`): the log was 261,089,316 bytes (2,259,773 lines) and the menu snapshot was taken about 31 s after the launch. Check at least 2 GB free before launching: 4.3 step 6 copies the log into `RUN`, which doubles the need when both are on one filesystem, and a repeat launch needs as much again, about 1.05 GB in all; 2 GB is about twice that. Watch the file's size during the launch; take no timing figure from a phase 2 run; only the order of lines is evidence, and the order across threads is weaker than within one.

### 2.3 Fit with existing modules

| Need | Reuse |
|---|---|
| Game check, fake process table | `common.game_state`, `common.games_up`, `common.PROC_ROOT` |
| Which game is the run's | `own_game.standing`, `run_record.read_game`, `profile_run.check_lock_is_ours` |
| Ini location | `profile_run.run_manager`, `status_of`, `launch_hold.ini_path` |
| Launch, ini edit and restore, saves protection, save copy | `launch-hold`; only its `restore_ini` changes, by one argument (below) (`launch_hold.py`, `edit_run_ini`, `_command`) |
| Process start time | `run_lock.pid_start_epoch` |
| Quit, context | `civ4-test auto status`, `quit` unchanged |

**One fix outside the new module, in the first package.** The guard restores by path (`launch.py`, `IniGuard.restore`, through `common.atomic_write`), so the game replacing the ini with a new file does not matter to it, and its backups' names (`*.bak-*-pre-saves-hold`) never match the game's `.bak`. But `atomic_write` copies the mode from the existing target (`shutil.copymode`), so it raises when the ini is **absent**: a game that died between renaming the old ini and writing the new one leaves the guard's restore failing, and `--restore-ini --yes` failing the same way with a traceback (`launch_hold.py`, `restore_ini`). This was reproduced on synthetic files, again on 2026-12-26 with the harness of that day; the backup keeps the owner's bytes, and the next launch is refused while it is left.

The fix: `atomic_write(path, data, mode_from=None)`. When `path` is absent and `mode_from` is given, the mode is copied from `mode_from`; in every other case it behaves as today, so a missing target without `mode_from` still raises, and so does a missing `mode_from`. `IniGuard.restore` passes its `backup`, `restore_ini` passes the backup it restores (`newest`). No other caller changes. Three test doubles replace `launch.atomic_write` with a two-argument function and must take `mode_from` too: two in `tests/harness/test_saves_guard_hardening.py`, one in `tests/harness/test_map_census.py`.

First package: `harness/pak_trace.py`, the fix, a line in `spike.py` and the `civ4-test` usage and case list, entries in `harness/INDEX.md` and `tests/harness/INDEX.md`, tests. Second package: the probe source and `pak-log`. In `launch_hold.py` only that one argument changes: launching, ini editing and waiting stay as they are. No guided script.

## 3. Phase 1 protocol (T09-3)

**L1** is a launch with the flag at 1. It runs first. **L0**, with the flag at 0, runs only when a **valid** L1 shows anything other than the six: the six views with the flag at 0 were already observed on 2026-12-23 (findings note, "The observed session"). That observation was the owner's own session and profile, not a controlled run: one reading, and the ini's bytes at launch are known only through the identical `.bak`.

### 3.1 Before

1. **Permission.** Ask the owner in this session, naming: launches that take over the display, **one expected, two at most, plus one repeat of an invalid launch**; a test profile applied to the real game folder and restored; ini edits through the guard; no `--launch-anyway`. When phase 2 may follow in the same sitting, the ask is the one of 3.6. Ask them to name one single-player Caveman2Cosmos save (`SAVE`), preferably of a small or standard map. It is only copied.
2. `civ4-test status`: no game, no run lock. Otherwise stop.
3. `civ4-test repl status`: AgentRepl current. If write mode is off, the **owner** runs `civ4-test repl on --write`.
4. **Loader stage.** Every repository whose stage the command below names has a clean tree, and the stage was built from its present head. `profile apply` does not check this by itself. With clean trees always add `--restage`: it runs the producers' own stage targets, which build the DLLs from nothing and refuse to stage one older than its source. A dirty tree (another session's work): **stop and ask**; never restage it unasked. After the apply (step 6), record in `RUN/stages.txt` each repository's `HEAD` and, for each stage, the `sha256sum` of its `stage.ini` and `MANIFEST.sha256`.
5. Record `sha256sum` of the profile's `CivilizationIV.ini` (`SHA0`). No `*.bak-*-pre-saves-hold` file may lie beside it: `profile apply` and `launch-hold` both refuse beside one, and it belongs to an earlier run (stop and follow the message). Note the owner's `autosaveinterval` and `hidepythonexceptions`: a key that already has the guard's value (0 and 1) says nothing in `bak_is_launch` or in rows W2 and W3, which then rest on the other key. If both have it, `bak_is_launch` is not evidence (the watch's inode test still is), and W2 cannot be told from W3: record "W2 or W3".
6. Apply the test profile, `RUN` being a new folder under the harness's output root:
   `civ4-test profile apply --run-dir RUN --stage loader --stage automation --loader --module automation@automation`
7. Copy the loader's existing session logs (`civ4ml`) into a folder under `RUN`: the loader keeps a fixed number of them, so each launch can delete an older one of the owner's. Copy the ini to `RUN/ini-before/CivilizationIV.ini` and check that the copy's hash is `SHA0`: `--restore-ini` restores only from a backup this run recorded, and has nothing to offer once that is gone.
8. **The archives of the run day.** List every `.fpk` file in the base game's `Assets/` and in the mod's `Assets/`, with its size from `stat`, into `RUN/archives.txt`. The names must be the six of the findings note. If they are, these sizes are the ones "the six" means in section 5, whatever they were on 2026-12-23. If a name is missing or new, stop before any launch: do 3.4 step 4, and report the list (row R5).

`save_copy_dir` is set in `harness/local.ini` or `--save-copy-dir DIR` is added to each `launch-hold` line.

### 3.2 A launch (`F` = 1 for L1, label `f1`; `F` = 0 for L0, label `f0`)

The repeat of an invalid launch uses the labels `f<F>r-...`; a snapshot repeated in the same game adds `-b` (`f1-game-b`). Section 5 reads the repeat's files in place of the first launch's.

**Before any further launch in the same `RUN`** (L0 or a repeat): 3.4 steps 1 to 3 have ended with the ini at `SHA0` and no backup open, and the earlier watch has exited. Stop it by its task if it still waits. The new watch refuses `watch-running` if it is still there (stopping a task may end only the wrapper): then wait for its own timeout, and launch nothing meanwhile. If `launch-hold` said that the save copy changed, give the next launch another `--save-copy-dir`: a changed copy is never overwritten, so the same folder is refused.

1. Run in the background: `civ4-test spike pak-maps --run-dir RUN --label f<F>-watch --watch`. Wait for its line `pak-maps: watching`. If it exits instead, fix the cause it names before launching.
2. Then run in the background:
   `civ4-test launch-hold --run-dir RUN --ini-set CONFIG.DisablePAKMemoryMapping=F --load-save SAVE`
   The ini guard sets the flag, and as on every run `autosaveinterval = 0` and `hidepythonexceptions = 1`. The key exists in the ini, so it is replaced, not added (`--ini-set` refuses a missing key: `launch.py`, `edit_ini`). If `launch-hold` exits before `context: game` was seen, whatever its code, the launch is invalid: go to 3.4.
3. Poll `civ4-test auto status --run-dir RUN` every 5 s until `context: game`. If not reached within 300 s: invalid launch; do not snapshot; go to step 5.
4. 60 s after `context: game` was first seen: `civ4-test spike pak-maps --run-dir RUN --label f<F>-game`. 60 s later the same with `--label f<F>-game2`. The first decides the views; both serve the address-space comparison. A refusal or exit 5 may be repeated once while the same game is up. A missing second snapshot makes only the address space "not shown".
5. Run `civ4-test auto quit --run-dir RUN` **in the background** and wait for its exit: with its own waits and the operator's it can outlast a foreground command. Then:

   | Result | Do |
   |---|---|
   | Exit 0 | Continue |
   | Exit 12, or any exit not listed (AgentRepl status stale or missing; **no** operator block is shown, `auto.py`, `cmd_quit`) | Run `civ4-test status`. No game: it has ended or crashed; continue. A game: ask the owner to use Exit Game, wait on `civ4-test status`, signal nothing. Either way the launch stays valid if the `-game` snapshot was written |
   | Exit 4, the game is not the run's | Touch nothing while that game runs. Print `own_game.next_steps(RUN)`, tell the owner, and wait on `civ4-test status`; when it has ended, go to 3.4. The launch is invalid and is not repeated in this session |
   | Exit 4, after the Exit Game block or an unattributed end | Wait on `civ4-test status` until no game runs; record the route and continue |
   | Exit 1, `hung-quit` FAIL | Report the FAIL; relay the Exit Game block if one is shown; the session ends after this launch |

6. Wait for both background commands (`launch-hold` holds the ini for 45 s after the game is gone). `launch-hold` required for a valid launch: exit 0 (18 is a crash: record it; the launch is invalid unless the `-game` snapshot was written first). The exit code decides validity only; what has to be restored is read from the state (3.4). A failed watch does not invalidate the launch.
7. Check: the newest launch's lines of `launch_hold.log` in `RUN` show a line `ini for this run (restored when the game ends):` whose list holds `CONFIG.disablepakmemorymapping=F` (the guard's own two edits come first; the key is in the file's spelling), and `ini restored`; `sha256sum` of the ini equals `SHA0`.

No menu step: a comparison at the menu after a game changes no verdict.

### 3.3 The game's start-up write: a check and an observation

- Each launch writes its own flag value through the guard and restores the owner's bytes afterwards, so no launch inherits the previous one.
- **The check that the game got the edited file** is the `.bak`: its flag is `F`, and it is the guard's edited file (`bak_inode_is_start` true; when the inode test is not usable (2.1), `bak_is_launch=yes`).
- **The value in the new ini is an observation, not a check.** A flag edited to 1 that comes back 0 is evidence (rows W1 to W3), and never makes a launch invalid. Read it together with the guard's two other edits.
- What the game writes at exit, if anything, is discarded by the restore and is not used.

### 3.4 Restore, after every launch and after any failure

**Nothing is launched, by the harness or by the owner, until this has ended**: the ini may still carry the flag and `autosaveinterval = 0`. `CivilizationIV.ini.bak` is replaced by the game and afterwards holds the run's edits; it is not a backup of the owner's file.

**These steps do not depend on how `launch-hold` ended.** Its exit code does not say what it left open: after a launch whose game was never seen it puts the ini back but keeps its ini and `Saves` backups open (exit 7, and some of 4 and 6), and after a game that was not the run's it leaves the `Saves` backup open (exit 4). Do every step each time. A command whose part is already done changes nothing and exits 0. Keep each command's output.

1. **Nothing runs.** `launch-hold` has exited or its process is gone, and `civ4-test status` shows no game and no lingering process twice, 60 s apart (a slow launch can still bring up a game). While a game runs, wait; signal nothing; if it is not the run's, tell the owner. If the process table cannot be read, or this is not reached in 30 minutes: the stop below.
2. **The ini.** `civ4-test launch-hold --run-dir RUN --restore-ini --yes`, whatever the hash is. It restores and removes a backup of this run, or says there is none. If it names a file `CivilizationIV.ini.kept-<stamp>`, that holds what the ini held before: tell the owner. Exit 3: back to step 1. Then compare the ini's hash with `SHA0`. If it differs, or the command failed (exit 4 or 5), note it, change the ini in no other way, and go on.
3. **The saves.** `civ4-test launch-hold --run-dir RUN --restore-saves` lists.
   - `no open backup` (exit 0): settled.
   - A list (exit 3): run it again with `--yes`. It puts back missing files, and closes the backup when no file is changed (exit 0). If changed files remain (exit 3), show the owner the list with its times; they choose `--yes --overwrite-changed`, or `--yes --keep-current` if they have played since.
   - A game runs, or a launch is still waited for (exit 3): back to step 1. The backup is held (exit 4): wait for `launch-hold`, then again.
   - Exit 5: once more; if it fails again, note it and go on.
4. **The profile**, only when the run is over, that is, no further launch follows in this `RUN`. When the watch has exited: `civ4-test profile restore --run-dir RUN`. It refuses (exit 4, nothing changed) while an ini or `Saves` backup of the run is open. Exit 5 with `independent restore check` lines means the profile is restored and the lock released, and something still differs from before the run (the ini, the applied profile or an installed file): note it. An `installed files not compared` line is not a pass for the installed files.
5. **The end.** The restore is complete when the ini's hash is `SHA0`, `--restore-saves` says `no open backup`, and `profile restore` exited 0. Anything else is the stop.

**The stop: `RESTORE-INCOMPLETE`.** It is reached when step 1 cannot be, or after steps 2 to 4 have each been tried: between two launches of one `RUN` too, where a failure in steps 1 to 3 ends the run, so step 4 is then due. Launch nothing, repair nothing by hand, and prompt the owner with:

- which of the three (ini, saves, profile) is not as it was, and the last message of its command verbatim;
- for the ini, whether it holds the run's edits (the flag, `autosaveinterval = 0`, `hidepythonexceptions = 1`) or other content, perhaps their own change since; the paths of `RUN/ini-before/CivilizationIV.ini` and of any backup beside the ini;
- for the saves, the folder of the copies that the command named;
- that they should not start the game while the ini holds the run's edits or the test profile is applied.

The owner decides. Afterwards run steps 1 to 5 once more. An ini difference that the owner says is their own change ends the stop; `profile restore` keeps answering exit 5 then. A launch that is still needed runs in a later session with a new `RUN`.

Snapshots, logs and the saves backup stay in `RUN`; keep it until the owner has checked their saves. Only labelled conclusions go into a repository, and only when the sitting's live work is over: until then they are written to `RUN/conclusions.md` (3.6).

### 3.5 Who does what, phases 1 and 2

The orchestrator is the main session. It runs every live command itself, as background commands of its own, and never through a subagent: a subagent cannot reach the owner, and stopping one would take the launch helper down with the ini unrestored. A subagent may prepare, dry-run and analyse.

| Step | Orchestrator | Owner |
|---|---|---|
| 3.1, 4.1 | Asks for permission, runs the checks, applies the profile | Gives the permission in the session, names the save, turns write mode on if it is off |
| 4.2, 4.4 step 1 | Sends the prompt, records and compares the values | Edits the launch option and puts it back; sends its value each time |
| 3.2, 4.3 | Watch, launch, polls, snapshots, quit. Keeps `civ4-test watch-prompts --until-run-ends` running, relays each `event=open` line at once, and reads the exit and output of every background command | Stays off the game. Uses Exit Game only when prompted |
| 3.4 | Runs every restore step; sends the prompt of `RESTORE-INCOMPLETE` | Decides on changed saves (step 3) and at that stop; later checks their saves |
| 4.5, section 5 | Reads the results or has a subagent read them, applies the table, records the row and the next step | Nothing; the verdict comes to them in T09-5 |
| 3.6 | Applies section 5 to phase 1, tells the owner the row and that phase 2 follows or does not | May end the sitting at any point |

`auto quit` sends its Exit Game block through the prompt channel, so `watch-prompts` reports it. With `auto quit` exit 12 no block exists and the orchestrator asks in its own words. No guided driver runs here, so `watch-prompts` never sees the end of a run: stop that command after 3.4. No guided script is written: phase 1 has no planned operator step, and the owner's only planned step in phase 2 is in the Steam client, outside the game.

### 3.6 One sitting for both phases

Phase 2 may follow phase 1 in the same sitting. It is never started because it was permitted: it starts only when section 5, applied to phase 1, says phase 2.

**One ask, two parts.** Ask at 3.1 step 1, before anything is applied:

- **Phase 1:** one launch expected, two at most, plus one repeat of an invalid launch.
- **Phase 2, only if phase 1's result calls for it:** one launch, plus one repeat if it is invalid, and a temporary edit of the Steam launch option, which the owner makes and undoes. Say already here what the log holds and where it goes (4.2 step 1), and check the free space (2.2).
- For both: a test profile applied and restored each time, ini edits through the guard, no `--launch-anyway`, and that the owner may stop at any point.

Launches that one phase did not use are not carried to the other. The permission for phase 2 ends with the sitting. The sitting ends after `hung-quit`, after `RESTORE-INCOMPLETE`, after a game that was not the run's, and when the owner says so; phase 2 then waits for a later session and a new ask.

**Between the phases**, in this order:

1. Phase 1's last launch is over and 3.4 is complete, `profile restore` included. The launch option has not been touched so far: it would slow and log phase 1.
2. Read the snapshots and the watch and apply section 5. Write the row, the values it rests on and the next step to `RUN/conclusions.md`, not to the findings note: an edit of the note would make this repository's tree dirty, and phase 2 applies this repository's automation stage.
3. Tell the owner the row and the next step. If it is phase 2, go on with 4.1; their permission covers it unless they say otherwise. If it is not, the live work is over.
4. **Stages.** Phase 2 applies the very stages phase 1 ran on, without `--restage`, when all of these hold: every `HEAD` is the one in `stages.txt`; `sha256sum -c MANIFEST.sha256` passes inside each stage; and the hashes of each `stage.ini` and `MANIFEST.sha256` are the recorded ones. The stages are then still what the recorded, clean heads built, and both phases compare like with like. If one of them fails, 3.1 step 4 applies in full, `--restage` included. The trees must be clean in either case; if another session has made one dirty meanwhile, stop and ask, as in 3.1 step 4.

**When the live work is over**, whichever phase was last, the conclusions of every `RUN` go into the findings note in one edit.

## 4. Phase 2 protocol (T09-4), only when section 5 sends you here

### 4.1 Before

Section 5 sent phase 1 here, and the probe did not contradict A2 or A3.

- **In the same sitting as phase 1:** 3.6 is done up to its stage check. Then 3.1 steps 2, 3 and 5 to 8, with a new `RUN` and, when the stage check held, no `--restage`.
- **In a later session:** 3.1 steps 1 to 8, with a new `RUN` and an ask that names **one launch, plus one repeat if it is invalid**, and the launch-option edit.

No save is needed. A second logged launch after Q0 is not covered: it needs a new ask and the launch-option edit again. Check free space (2.2). If the home folder already holds `steam-8800.log`, tell the owner it will be overwritten.

### 4.2 The launch option (the owner edits it)

Where: Steam client, Library, Beyond the Sword, Properties, General, Launch Options.

1. Prompt the owner: what will change (a debug log of the compatibility layer is written to their home folder, the start will be much slower, the log holds paths and environment variables and stays on this machine) and why. Ask them to send the current value verbatim; record it as `OLD`, home paths redacted when it goes into the findings note.
2. If `OLD` already sets `PROTON_LOG` or `WINEDEBUG`, stop and ask.
3. New value, keeping everything in `OLD` (the loader's library override lives there). Let `VARS` be `PROTON_LOG=1 WINEDEBUG=<channel set from the probe>`:
   - `OLD` contains `%command%`: `VARS OLD`
   - `OLD` is non-empty without `%command%`: `VARS %command% OLD`
   - `OLD` is empty: `VARS %command%`
4. The owner confirms the edit is in place.

### 4.3 The launch

1. Background: `civ4-test launch-hold --run-dir RUN --ini-set CONFIG.DisablePAKMemoryMapping=1`
2. Poll `civ4-test auto status --run-dir RUN` every 10 s until `context: menu`, up to 900 s, and watch the size of `steam-8800.log` against the free space (2.2). On timeout with the game up, continue with step 3 and note it.
3. `civ4-test spike pak-maps --run-dir RUN --label p2-menu` (a repeated launch: `p2r-menu`, and `RUN/p2r/` for its log; the conditions of 3.2 for a further launch hold)
4. Quit as in 3.2 step 5, with `p2-menu` in place of the `-game` snapshot. A slow, logging game could trip the hung-quit limits; if the owner is at the keyboard and the quit command is refused, use the Exit Game block.
5. Wait for `launch-hold`, then the check of 3.2 step 7.
6. Copy the log from the home folder to `RUN/p2/steam-8800.log` (copy; do not move or delete the owner's file).

### 4.4 Restore, also after any failure

1. Prompt the owner to put the launch option back to `OLD`; ask them to send the value now in the field and compare it byte for byte with `OLD`. Record both. If a repeat follows at once, this waits until after it.
2. Section 3.4. It does not wait for the owner's answer to step 1, but nothing is launched for play until both are done.

### 4.5 Analyse (no game)

`civ4-test spike pak-log --log RUN/p2/steam-8800.log --maps RUN/pak-maps/p2-menu.json --ini-path <the ini's host path> --out RUN/p2/pak-log.json`

On `incomplete`, the filter may be corrected and run again on the kept log without another launch.

## 5. Decision table

"The six" means the six archives of the findings note's table by `name_key`, one view each, `bytes` equal to the size recorded on the run day (3.1 step 8) rounded up to 4 KiB, and no other archive. "L1's views" are the archives in L1's `-game` snapshot and in the `archive_events` of its watch together. H1 to H4 are those of the trace plan. "H2 (this key's read)" is a read quirk of this key, which no phase 1 or 2 observation excludes.

### 5.1 Validity (check first)

The rows "No new ini seen" and `hung-quit` are notes: they decide no next step for a launch that can be read. Of the other rows, the first that applies decides, before 5.2.

| Condition | Result |
|---|---|
| No new ini seen (same inode and times as at start) | Record "no start-up write"; this is not invalid and is not repeated. The `.bak` check is not applied, so the launch carries no proof that the game took the edited file; say so wherever it is used. For 5.2 it counts as a valid `.bak`; with R1 the wrong-file half of H2 stays open too. When the watch did not exit 0, "no new ini" means the ini still holds the guard's edits and its `mtime_ns` is before `launched_epoch` |
| No `-game` snapshot; the `.bak` check of 3.3, where applied, fails; `launch-hold` exit is not 0 (18 after the `-game` snapshot excepted); or the restore hash differs | Launch invalid. Repeat it once, if the one repeat of phase 1 is unspent; after `RESTORE-INCOMPLETE`, or a game that was not the run's, the repeat runs in a later session. **L1**, no valid launch after that: phase 2 when the last failure was the `.bak` check, else stop and report. **L0**, no valid launch after that: rows R2 to R4 are read from L1 alone, against the 2026-12-23 observation, and address space is "not shown" |
| A new ini holds neither `0` nor `1`, or lacks the key; or L0's new ini does not hold `0` | Not expected: stop and report; no L0 is run after such an L1 |
| `hung-quit` | The sitting ends after the restore, phase 2 included (3.6). A launch whose snapshot was written is read as usual. An L0 or a repeat still needed runs in a later session, with the owner's permission given there |
| A valid L0 does not list the six | Baseline not reproduced: nothing is decided. Stop; report the list found |

### 5.2 Phase 1: the views

Only a valid L1 is read here. Take the first row that applies, in the order shown (R5 is first). After R5 or R1 phase 1 is done with one launch. Otherwise run L0 before using the row: a valid L0 that does not list the six ends the trace by 5.1.

| Row | Observation | Verdict | Next |
|---|---|---|---|
| R5 | L1's views hold an archive outside the six, or one of the six with other `bytes` or more than one view; or 3.1 step 8 found another set of archives | Record the difference; nothing decided | Stop and report, whatever the ini shows (5.3) |
| R1 | L1's snapshot lists the six | The flag did not remove the views, as far as L1 shows. Compared with the 2026-12-23 observation at flag 0 (limits in section 3). H1, H2 (this key's read), H3, H4 open | H3 step (5.4), then phase 2 |
| R2 | An archive is in L1's `archive_events` but not in its snapshot (mapped, then unmapped), or L1's view history is not usable (2.1) | Nothing decided | Phase 2, whose log lists every archive view with its unmap (rows Q8 and Q9) |
| R3 | L1 has no views, in the snapshot or in the watch | **Flag honoured** under this profile. H1, H3, H4 killed for it. The earlier failure is not reproduced; its cause cannot be reconstructed (findings note) and is put under H2 `[inferred]`. Then decide **address space gained** (below) | T09-5, gained or not shown: the flag works, so phases 2 and 3 have nothing left to find. It puts the figure, or "not shown", to the owner, and may revise FIX-003 to a configuration instruction that names the profile. **It carries FIX-003's obligation that is still open**: a long session and a large map load with the flag set have not been tested. Until they are, the instruction says so |
| R4 | L1's snapshot lists some of the six, not all | Flag honoured (H2 killed). The remaining ones bypass it: H1, H3, H4 open | H3 step (5.4), then phase 2 |

**Address space gained** (rows R3 and R4) is reported apart from "flag honoured". Each launch has two snapshots, 60 s and 120 s after `context: game` was first seen, same save. `G` is the L0 value minus the L1 value at 120 s, computed for `below_4g_bytes` and for `below_4g_accessible_bytes`; the smaller is used. `D` is the largest change of either sum between the two snapshots of one launch. `U` is the archive bytes mapped in L0 and not in L1. Report `G`, `D` and `G` as a share of `U`. "Yes, by about G MiB" when `G` is greater than `D`; otherwise "not shown". This is the gain shortly after loading; memory the fallback fills later in play is not measured. Whether the amount is worth an instruction is the owner's decision.

**Profile.** Every verdict is labelled with the profile it was seen under: the test profile (loader and automation module), not the owner's play profile.

### 5.3 Phase 1: the flag in L1's new ini, read with 5.2

These rows add to the verdict and change no next step: R5 stops the trace, R3 goes to T09-5, and R1, R2 and R4 go to phase 2, whatever the ini shows.

| Row | Observation | Meaning | Effect |
|---|---|---|---|
| W1 | New ini holds flag `1` | The write carried the value. A copy of the file and a write from memory both give this, so it does **not** show the engine read the key | None; no hypothesis moves |
| W2 | New ini holds flag `0`, and at least one of the guard's two other edits is there | The write carried those and not this one: it was not a byte copy of the edited file, and the value the game wrote for this key was 0. H2 (this key's read) supported `[inferred]`; not established, since the engine or the mod could set the value after reading it | With R1: recorded as the leading candidate; the checkpoint after phase 2 weighs phase 3 for the read |
| W3 | New ini holds flag `0` and both of the guard's other edits are gone | The new file did not come from the edited one | H2 (wrong source) supported; phase 2's `ini_open` tests it |

A W2 or W3 together with R3 or R4 contradicts the views (the flag was honoured): record both, and the views decide. No new ini is the first row of 5.1.

### 5.4 The H3 step (from L1's watch, after R1 or R4)

It grades H3 before phase 2 and does not replace it.

After R4, H2 is already killed: read these rows without it.

It covers every archive in `archive_events`.

| Row | `f1-watch` result | Verdict | Next |
|---|---|---|---|
| S1 | Every view is `between` or `after-write` | H3 unlikely, not excluded. H2 (this key's read), H1, H4 open | Phase 2: it adds what the watch cannot show, `ini_first_read` (opening a file to rename it is not reading it), any later open of the ini, and the paths the game opens. The trace plan puts the phase 3 checkpoint after it |
| S2 | Any view is `before-rename`, `ini_renamed_epoch` and `ini_written_epoch` are both null, or the view history is not usable (2.1) | H3 open | Phase 2 |

### 5.5 Phase 2

After R4, H2 is already killed: read these rows without it.

**Validity.** No `p2-menu` snapshot, `launch-hold` exit not 0 (18 after the snapshot excepted) or a restore difference: invalid, repeat once (as in 5.1, in a later session after `RESTORE-INCOMPLETE`). A failed `bak_is_launch` (flag 1): run `pak-log` first; if `ini_open` is `other-file`, row Q1 applies; otherwise invalid. No new ini (first row of 5.1) is not invalid here either. A second invalid launch: checkpoint, with what was recorded.

A snapshot with an archive outside the six, or one of the six with other `bytes`: checkpoint, unless Q0 applies. A menu timeout with the game up is noted: an archive missing from that snapshot then shows nothing, so rows Q3, Q4 and Q9 give no verdict; their next step stands.

Take the first row that applies.

| Row | Observation | Verdict | Next |
|---|---|---|---|
| Q0 | `pak-log` `incomplete` after the filter was corrected | Undecided | Checkpoint: a second logged launch or phase 3 (5.7) |
| Q1 | `ini_open = other-file` **and** `bak_is_launch=no` in this launch | H2 (wrong file) supported. Established only if that file's own flag explains the views (it is not `1`, and archives are mapped) | Established: stop, T09-5 writes a configuration instruction naming that file. Else checkpoint |
| Q2 | `ini_open = other-file` but `bak_is_launch=yes` | Contradiction: record both; nothing decided | Checkpoint |
| Q8 | `views` holds an archive with no view in the snapshot (mapped, then unmapped before the menu) | This answers R2: at flag 1 the game does map that archive and drops the view. The flag did not stop that mapping; the archive holds no address space at the menu. Record `order` with it. H1, H2 (this key's read), H3, H4 open | Checkpoint |
| Q9 | `order = no-views`, and there are no L1's views to compare with (none seen, or no valid L1) | No archive is mapped before the menu. Whether one is mapped later is not known; nothing decided | Checkpoint |
| Q3 | `order = no-views`, and L1 had views | They are mapped at game load, long after start-up: H3 killed `[inferred]`; H1, H2 (this key's read), H4 open | Checkpoint |
| Q4 | At least one archive is at the menu, and at least one of L1's views is not | The others are mapped later: H3 killed for those `[inferred]`. The present ones are read with rows Q5 to Q7 | Checkpoint, whatever the order row says |
| Q5 | `order = maps-first` | H3 supported by the log order | Stop. T09-5: revise FIX-003 to the loader earliest-phase need, stating this strength |
| Q6 | `order = mixed` | H3 supported for the archives mapped first; H1, H2 (this key's read), H4 open for the rest | Checkpoint |
| Q7 | `order = ini-first` | H3 unlikely, not excluded: the order of opening the file is not the order of setting the byte `[gap]`. H1, H2 (this key's read), H4 open | Checkpoint |

H1 and H4 are not told apart by phase 1 or 2: neither records which code made a view. Phase 3 does that.

### 5.6 A run without the mod: not included

With the mod off only `Art0.FPK` is expected to be mapped (findings note, "What should change in the phase 1 design"). No row above changes its next step on that answer: a partial effect already shows per archive (R4), and if nothing skips, the same hypotheses stay open whether or not `Art0.FPK` alone would skip. The checkpoint may ask for it when it weighs phase 3.

### 5.7 Where each outcome goes

The probe's result alone ends nothing: it is known before phase 1 and changes only the third row. Every path ends in T09-5, also when nothing was decided: it then records which hypotheses stay open, and FIX-003 stays deferred. "Stop and report" above means that.

| Outcome | Next step |
|---|---|
| R5 (any W); baseline not reproduced; unexpected value in a new ini; L1 without a valid launch, the last failure not the `.bak` check | T09-5, undecided |
| R3 (any W) | T09-5, with the open obligation of 5.2 |
| R1 with S1 or S2, R4 with S1 or S2, R2 (each with any W); L1 without a valid launch, the last failure the `.bak` check | Phase 2 (4.1), in the same sitting when 3.6 allows it. When the probe contradicted A2 or A3: the checkpoint, without a phase 2 run |
| An L0 or a repeat still needed after `hung-quit`, `RESTORE-INCOMPLETE` or a game that was not the run's | The same phase again in a later session, then this table |
| Q0 | Checkpoint |
| Q1 established; Q5 | T09-5 |
| Q1 not established; Q2; Q3; Q4; Q6; Q7; Q8; Q9; a phase 2 snapshot outside the six; phase 2 invalid twice | Checkpoint |
| Phase 3 ended, or cannot proceed within the trace plan's limits | T09-5 |

**The checkpoint** comes after phase 2, as the trace plan sets it. The orchestrator decides there whether phase 3 is needed, from the evidence of phases 0 to 2, and records the decision and its reason in the findings note (after the live work, 3.6). Its default is phase 3; the other answer is T09-5, when the evidence already locates the cause or phase 3 could not add to it.

It is reached without a readable phase 2 result in two cases only, and the record then says so: the probe has shown that phase 2's log could not be read (phase 1 has run, and no phase 2 launch is spent), or the log could not be read (Q0). After Q0 a second logged launch comes first when the log shows a cause that a changed setting removes (a missing channel, a full disk); it happens once.

**Phase 3 has no design here.** T09-6 starts by writing one, for the form the checkpoint chooses (reading the code, or a test module), and builds or reads nothing before it is reviewed.

## 6. Offline tests

In `tests/harness/test_pak_trace.py`, on the fake process table (`FakeProcTable`; add a `maps(pid, text)` helper to `fake_proc.py`), a fake manager status, and the run-record helpers `record_own_game`. No test reads the real table.

First package, `pak-maps`:

1. Six archives, one in three non-adjacent segments: six groups, correct bytes and `views`.
2. Upper, lower and mixed case names; a path with spaces and an apostrophe; a ` (deleted)` suffix; two paths with one inode (one group); one name under two inodes (two groups); a path outside the game folder; `r-xp` and `r--p` views.
3. `x.fpk.bak`, `fpk.dat` and an anonymous line are not archives; a large non-archive file is in `other_large`. The below-4 GiB sums with a range across 4 GiB, one above it and a `---p` range.
4. Ini and `.bak` values, mixed-case key, key absent, files absent. `bak_is_launch`: yes for a renamed edited file (a real `rename` in the test folder) whose mtime is before `launched_epoch` and ctime after it; no for an old `.bak`, and for one without the guard's edits.
5. Refusals, each writing nothing: no game; lingering; launch waiting; a game with no record; another pid; the same pid with another start time; two games; unreadable table; another run's lock; existing label.
6. Empty `maps`; no exe line; truncated last line; `unstable`; a pid replaced between the two reads (`game-changed`, through a seam that edits the fake table).

`--watch`, with an injected clock and sleep that edit the fake table and the ini between samples:

7. `after-write`, `between`, `before-rename` (including present at the first sample and within 0.1 s of an event); `bak_inode_is_start`; no rename and no new ini; ini absent for some samples; an empty then complete new ini (the complete one counts); a view that disappears (`last_seen`).
8. A game that is up at the start is refused (`game-already-up`); the ready line comes after the manager call and before the first wait; a launch entry that becomes `failed` ends the wait; an unreadable table for some scans is counted and ends nothing; a record that is not finished at first and then proven is accepted; an interrupt writes nothing; an unproven or different recorded game writes nothing; one double sighting is counted, two in a row write nothing; `no-game` and `no-sample`; a partial `maps` sample is skipped and counted.
   Also: a second watch in the run is refused `watch-running` while the first lives, and not after it ended; `first_sample_delay` and the two gaps; `bak_inode_is_start` null without `ini_at_start`; a manager error, a `launch_hold.Stop` and `standing` answering `no-game` each give their word and exit code and no traceback; a failure while publishing leaves no file of the label.
9. `atomic_write` onto a missing target, through `IniGuard.restore` and `restore_ini`, with the backup's mode; without `mode_from` a missing target still raises and leaves no temporary file.

Second package, `pak-log`, on fixtures in the probe's line forms. The `ini-first` case is a pair of committed files, `tests/harness/fixtures/pak-log/ini-first.log.txt` and `ini-first.maps.json`, whose ini path is `C:\users\steamuser\Documents\My Games\Beyond the Sword\CivilizationIV.ini`; the dry run below reads it too:

10. `ini-first`, `maps-first`, `mixed`, `no-views`; `ini_open` `edited` through a link, `other-file`, `unresolved` (relative, short, missing) and `none`.
11. Handle reused after `close`; two threads with interleaved entry and result lines; a second Windows process mapping at the same address (ignored); an earlier view at the same base (the last one wins); a view unmapped before the snapshot (listed with its `unmap_line`, `persists` false, and deciding when the archive has no other); a large view tied to no file (`views_untied`, `incomplete`).
12. Each `incomplete` cause, exit 1, including `maps-first` and `mixed` with a relevant unparsed line or an unresolved ini open before the first view. Torn lines: cut at any point, and two lines run together.
13. A generated log of one million irrelevant lines is streamed within the suite's memory limit.

Also: the dispatcher tests know the verbs (`_KNOWN_SPIKE`, and `pak-log` in `_OFFLINE_SPIKE`, both in `tests/harness/fake_proc.py`). `make check` exits 0, including the no-bytes gate over the fixtures (write fixtures with short invented addresses; if the gate rejects them, report it and do not add an allow-list entry).

**Dry run for the review of T09-1**, once, over both packages. The command lines of phases 1 and 2 can be dry-run against a synthetic folder, except those named at the end. The manager names a documents folder for a folder it was told about with a prefix (`installs add --prefix`): shown on 2026-12-26 with `installs add` and `detect --json` on a placeholder folder. The commands from `profile apply` on were checked by reading only and have not been run `[inferred]`. They read the real process table, so they need the game down; they need no owner permission, because nothing real is touched.

Make a throwaway folder `T` outside every git tree, holding:

- `T/game/Civ4BeyondSword.exe` (any text) and the empty file `T/game/civ4-test-synthetic`;
- `T/pfx/dosdevices/` with the links `c:` to `../drive_c` and `z:` to `/`;
- `T/pfx/drive_c/users/steamuser/Documents/My Games/Beyond the Sword/` with an invented `CivilizationIV.ini` (`[CONFIG]` with `disablepakmemorymapping = 0`, `AutoSaveInterval = 4`, `HidePythonExceptions = 0`) and an empty `Saves/`;
- `T/any.CivBeyondSwordSave` (any text), and the folders `T/home`, `T/work`, `T/copies`.

In one shell used for nothing else, so that neither the real run lock nor the manager's real lists are touched:

```bash
export HOME=T/home XDG_CONFIG_HOME=T/home/config XDG_DATA_HOME=T/home/data XDG_STATE_HOME=T/home/state XDG_CACHE_HOME=T/home/cache CIV4_TEST_WORK=T/work
civ4ml-manager installs add T/game --store steam --prefix T/pfx
civ4-test profile apply --game-dir T/game --run-dir T/work/profile-runs/dry --stage loader --stage automation --loader --module automation@automation
civ4-test launch-hold --run-dir T/work/profile-runs/dry --ini-set CONFIG.DisablePAKMemoryMapping=1 --load-save T/any.CivBeyondSwordSave --save-copy-dir T/copies --dry-run
civ4-test launch-hold --run-dir T/work/profile-runs/dry --ini-set CONFIG.DisablePAKMemoryMapping=0 --load-save T/any.CivBeyondSwordSave --save-copy-dir T/copies --dry-run
civ4-test spike pak-maps --run-dir T/work/profile-runs/dry --label f1-watch --watch --appear-timeout 5
civ4-test spike pak-maps --run-dir T/work/profile-runs/dry --label f1-game
civ4-test launch-hold --run-dir T/work/profile-runs/dry --restore-ini --yes
civ4-test launch-hold --run-dir T/work/profile-runs/dry --restore-saves
civ4-test profile restore --run-dir T/work/profile-runs/dry
# phase 2, a new run folder on the same stages
civ4-test profile apply --game-dir T/game --run-dir T/work/profile-runs/dry2 --stage loader --stage automation --loader --module automation@automation
civ4-test launch-hold --run-dir T/work/profile-runs/dry2 --ini-set CONFIG.DisablePAKMemoryMapping=1 --dry-run
civ4-test spike pak-maps --run-dir T/work/profile-runs/dry2 --label p2-menu
civ4-test spike pak-log --log ini-first.log.txt --maps ini-first.maps.json --ini-path "T/pfx/drive_c/users/steamuser/Documents/My Games/Beyond the Sword/CivilizationIV.ini" --out T/work/profile-runs/dry2/pak-log.json
civ4-test launch-hold --run-dir T/work/profile-runs/dry2 --restore-ini --yes
civ4-test launch-hold --run-dir T/work/profile-runs/dry2 --restore-saves
civ4-test profile restore --run-dir T/work/profile-runs/dry2
```

`T` stands for the absolute path. `civ4ml-manager` must be on `PATH` or named in `CIV4ML_MANAGER_BIN`, and both stages must be built. Expected: each `launch-hold --dry-run` exits 0 and prints `DRY RUN`, `ini guarded:` with a path under `T`, and the manager's launch line; the watch prints its ready line and, after 5 s, refuses `no-game` with exit 4; each snapshot refuses `no-game` with exit 4; `pak-log`, given the two fixture files by their paths, exits 0 with `ini_open` `edited` and `order` `ini-first`; `--restore-ini` and `--restore-saves` find nothing to restore; each `profile restore` exits 0, and the second run starts after the first has released the lock. **Stop if a path that is written, guarded, copied or launched is not under `T`.** Three kinds of path outside it are expected, all only read: the stages, the two fixture files, and the manager's binary that `profile apply` and `profile restore` name first. The dry run does not check that the ini has the key and edits nothing; the offline tests cover that. If `profile apply` refuses the synthetic folder, `civ4-test profile plan` with the same spec is the evidence, and the refusal is reported. When the probe contradicted A2 or A3, leave out the `pak-log` line.

Not dry-run, and what covers it instead:

| Step | Covered by |
|---|---|
| `auto status`, `auto quit` | They need a running game. They are used unchanged; the harness's own tests cover them |
| A watch or snapshot of a real game | Tests 1 to 8 |
| The launch option (4.2) | Only the owner can edit it. The review checks the three forms of 4.2 step 3 on paper, with the probe's channel set |
| `steam-8800.log` being written, and copied | The probe shows the line forms; the file's name and place are read from the `proton` script (2.2). First seen in the live run |
| Restoring real edits | The harness's own tests, and test 9 |

## 7. Deviations from the trace plan

| Plan | This design | Reason |
|---|---|---|
| Phase 1 runs flag 0 and flag 1 | Flag 1 first; flag 0 only when a valid flag 1 launch shows anything but the six | The six views at flag 0 are already observed (section 3, with its limits) |
| A control key proves the ini is read | No control launch and no control key | The `.bak` check shows in each launch that the game took the edited file; that this file and section are honoured is already observed (section 1), and a further launch would not show this key's parse |
| Phase 1 takes snapshots | It also samples during start-up (`--watch`) | Gives ordering evidence without a launch-option edit |
| Snapshot at the main menu and again after loading a save | Load at launch, two snapshots a minute apart, quit | The menu reading changes no verdict; the cold menu is read in phase 2 |
| The game is ended with the module's `menu`, then `quit` | `auto quit` only | It works from a game as from the menu; nothing is read at the menu after a game |
| Phase 2 follows when phase 1 leaves H1, H3 or H4 open | The same, except that a changed set of archives, a baseline not reproduced or an unexpected ini value stops the trace | Phase 2 would be compared with a baseline that no longer holds |
| The tooling task includes the log filter | The same, as a second package that starts with a format probe; both packages are built, reviewed and gated before phase 1 (decided by the owner, 2026-12-26, replacing 2026-12-23) | Phases 1 and 2 can run in one sitting |
| Phase 1 and phase 2 are separate owner-present runs | They stay separate runs, each with its own run folder, launches and restore, but may share one sitting and one permission ask (3.6) | One appointment for the owner; section 5 still decides between them |
| The checkpoint comes after phase 2 | The same; it is also reached when phase 2's log cannot be read (the probe, or Q0) | There is then no phase 2 result to wait for (5.7) |
| The added `DisablePAKMemoryMapping` line | The existing line's value is replaced | The key is in the ini |
| Phase 2 separates H3 from H1 by a different open kind | Phase 2 separates H3 (and the wrong-file case of H2) only | All mapped archives are the six, so there is nothing to compare them with |

## 8. Open questions

- Assumptions A1 to A7 are settled by the format probe.
- Which Proton build runs the game on the run day: the log header names it, and the `[observed]` statements of 2.2 are for the build named there.
- Whether the game writes its new ini from memory or copies the file; rows W1 to W3 are weaker for not knowing.
- Whether a rename moves `ctime` on every profile filesystem. It matters only for the fallback `.bak` test and `ini_renamed_epoch`; if `bak_is_launch=no` while the watch's inode test passes, the fallback is wrong, not the launch: report it.

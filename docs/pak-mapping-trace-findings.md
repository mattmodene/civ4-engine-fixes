# Pak Memory-Mapping Trace: Findings

**Purpose**: What the root-cause trace of [FIX-003](./architecture/adrs/fix/FIX-003-pak-memory-mapping-lever-deferred.md) item 1 has found, one section per phase of the [trace plan](./pak-mapping-trace-plan.md), with the checkpoint decision after phase 2. Evidence labels are the project's ([CEF index](./architecture/adrs/cef/INDEX.md#evidence-labels)). This note holds conclusions only: no ini contents, mapping tables or captured data. This note cites FIX-003 as it stood before FIX-004 superseded it; the record now in the repository is shorter.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Phase 0: desk check (2026-12-23)

No game was launched and no executable or DLL byte was read. One passive observation was added: the maintainer happened to be playing (Steam build, Proton, with Caveman2Cosmos), and the game's mapping table was read once.

Points marked "Phases 1 and 2" were added on 2026-12-28, where the later runs correct or settle what this section said.

### Summary

- The six mapped archives are the base game's `Art0.FPK` and the five archives of Caveman2Cosmos. They are **all** the archives of that configuration `[observed]`.
- The flag is in `[CONFIG]`, spelled all in lower case, once, with the value `0`, in the ini of the Steam install's Proton prefix `[observed]`.
- The game writes that ini anew during start-up, about ten seconds after the process starts `[observed]`. It did not write it at the one clean exit that could be checked `[observed]`. **Phases 1 and 2:** ten seconds is not the time of the only write. The game writes the file anew more than once during start-up; in the phase 1 launch the first new file appeared about 4 seconds after the process started and a further one about 16 seconds after it `[observed]`.
- None of H1 to H4 is settled. Several points below should change the phase 1 design.

### The archives

Sizes of the files on the Steam install, against the mapping table of the running game. Each view starts at file offset 0 and is as long as the file rounded up to a 4 KiB page; each file has exactly one view `[observed]`.

| Archive | Where it lives | Size in bytes | MiB | MB (10^6) | Size recorded in FIX-003 |
|---|---|---|---|---|---|
| `Art0.FPK` | base game `Assets/` | 332,136,700 | 316.75 | 332.1 | 316 MB |
| `C2C0.FPK` | the mod's `Assets/` | 268,435,448 | 256.00 | 268.4 | 256 MB |
| `C2C1.FPK` | the mod's `Assets/` | 268,435,416 | 256.00 | 268.4 | 256 MB |
| `C2C2.FPK` | the mod's `Assets/` | 268,435,432 | 256.00 | 268.4 | 256 MB |
| `C2C3.FPK` | the mod's `Assets/` | 117,092,276 | 111.67 | 117.1 | 112 MB |
| `C2CPatch0.FPK` | the mod's `Assets/` | 19,486,724 | 18.58 | 19.5 | 19 MB |

- **The match is unambiguous if the record's "MB" is read as MiB** `[inferred]`. In decimal megabytes four of the six do not fit. The record's 316 is 316.75 MiB cut off rather than rounded. The three 256 MiB packs are told apart only by name, not by size.
- The six views total about 1,215 MiB, the record's "about 1.2 GB" `[observed]`.
- `C2CPatch0.FPK` was last modified after FIX-003 was accepted (file time), so its bytes may differ from those of the recorded test; its size still fits `[observed]`.
- **No other `.FPK` is loaded or loadable in this configuration**: the Steam install's Warlords and Beyond the Sword `Assets` folders hold none, and the only others under the game folder are the mod's five, reached through its folder under `Mods/` `[observed]`.
- A second install on the same machine (GOG) has a different base set, four `Assets*.fpk` files of about 100, 100, 100 and 26 MiB, in lower case `[observed]`. The recorded sizes therefore belong to the Steam install `[inferred]`.
- The mod is reached through a symbolic link under `Mods/`, and the mapping table shows the link's target, not a path inside the game folder `[observed]`.
- The views show as read and execute, as FIX-003 records. FIX-003 also records, from the binary, that the engine asks for a read-only mapping; why the table shows execute permission was not determined `[gap]`. **Phases 1 and 2:** determined. The compatibility layer's log shows it forcing execute permission on each of these views when it maps them `[observed]`; the process asked for a read-only section.

### The flag and the ini

**Where the flag sits** `[observed]`:

- Section `[CONFIG]`, key spelled `disablepakmemorymapping`, value `0`. It appears once; the file has no duplicate key and no duplicate section.
- The same spelling, section and value hold in every copy of the Steam profile's ini found, the earliest of them dated 2026-10-08, and in the GOG profile's ini. No copy with the value `1` exists, so the earlier in-game test of the flag cannot be reconstructed.

**Which ini the game reads.** The one in the Steam install's Proton prefix, under `Documents/My Games/Beyond the Sword/`:

- The running game wrote it during start-up; none of the other inis found (both installs, their prefixes, the mod folder) was written since that start `[observed]`.
- The command line names the mod and no `/altroot=` `[observed]`, and the game folder holds no `CivilizationIV.ini` `[observed]`.
- That the file it writes is also the file it reads is `[inferred]`. It agrees with the project's earlier observation that a key the harness edits in this file takes effect ([agent guide](../AGENTS.md), `HidePythonExceptions`). **Phases 1 and 2:** `[observed]`; the game process opens this file for reading before it writes it (phase 2).
- The mod's own `Caveman2Cosmos.ini` has a `[CONFIG]` section with no archive-mapping key `[observed]`.

**Whether the game rewrites it: yes, during start-up** `[observed]`, from file times and the loader's logs of two sessions:

- In the observed session the ini is a new file created about 10 seconds after the process started, within 2 ms of the loader log's `python-ready interposed` line. The `.bak` beside it is the file the previous session created the same way, again within 2 ms of that line.
- The `.bak`'s metadata changed about 2 seconds after the loader's first log line of the current session. The reading that the old ini is renamed to `.bak` then, and a new one written later, is `[inferred]`. **Phases 1 and 2:** `[observed]`; the old ini is moved to `.bak` and a new file is moved into its place.
- The previous session ended with a clean exit about two minutes after its start, and the file it had written at start-up was not written again `[observed]`. One session, with no settings known to have changed, does not show that the game never writes at exit `[gap]`. **Phases 1 and 2:** the two later sessions, each ended by the automation module's quit, show no write at exit either `[observed]`. This still does not show that the game never writes at exit.
- The written file has the same sections, key names, key order and comments as the one before it; its bytes are identical `[observed]`.
- Key names are a mix of lower and mixed case; this key was already lower case in the earliest copy. Nothing seen supports a rewrite that lower-cases the file on exit. Whether the engine's lookup ignores case is `[gap]`.

### The observed session

At the time of the mapping-table reading the flag in the ini was `0`, a save had been loaded (loader log), and all six views were present `[observed]`. **It is not the phase 1 control run**: the session was the maintainer's own, the launch was not prepared or recorded, and the ini had been rewritten by the game after launch, so its bytes at launch are known only as far as the identical `.bak` shows.

### What phase 0 settles

| Hypothesis | After phase 0 |
|---|---|
| **H1** (a path or mode that misses the skip condition) | Open. There is no "ordinary archive" that skips mapping while the six do not: the six are every archive loaded. If H1 holds, it holds for the base archive as well as the mod's. |
| **H2** (ini quirk) | The "wrong file or section" half is not supported for the present setup: one live ini, the key in `[CONFIG]`, no duplicate. It cannot be checked for the earlier test, which left no copy. A read quirk (case, when the file is read, what the start-up write does to an edited value) stays open. |
| **H3** (read after the archives are mapped) | Open. The times above are of writes; when the key is read and when the archives are mapped were not observed `[gap]`. The loader's log shows the mod's DLL loaded about 0.6 s before the `.bak` changed `[observed]`, so the game had already chosen its mod: the rename, if it is one, is an upper bound on the game's first handling of the ini, not that first handling `[inferred]`. |
| **H4** (not the engine's pak mapper) | Open. One whole-file view per archive agrees with the whole-file mapper FIX-003 describes, and does not show which code made them `[inferred]`. |

### What should change in the phase 1 design

1. **Do not expect a contrast inside one run.** With the mod loaded every archive is one of the six, so the comparison has to come from flag 0 against flag 1. A run without the mod, where only `Art0.FPK` should be mapped `[inferred]`, would separate base from mod archives.
2. **The plan's control key is not a control as written.** The harness sets `HidePythonExceptions=1` in every run unless told otherwise, so both runs would carry it. It needs a different value per run, set explicitly, and a Python error to show its effect. Even then it shows only that the ini was read, not that it was read before the archives were mapped. The ini's mod key, used without the mod on the command line, would have to be read before the mod's archives are mapped `[inferred]`; this is untested.
3. **Edit the existing line; never add a second spelling.** The harness's ini editor matches keys without regard to case and keeps the file's spelling (read from `harness/launch.py`). A hand edit that adds `DisablePAKMemoryMapping` beside the existing lower-case line would leave two keys, and which one wins is `[gap]`.
4. **Record the ini after the start-up write**, in the same snapshot as the mapping table. A `1` turned back into `0`, or kept, is evidence about what the game had in memory when it wrote the file `[inferred]`. Restoring must allow for the start-up write and the replaced `.bak`.
5. **The snapshot must match archive names without regard to case** (`.FPK` on Steam, `.fpk` on GOG), must not filter on the game folder's path (the mod's archives appear under their real location), and must not require read-only permissions on a view.

## Phase 1: mapping table and start-up watch (2026-12-28)

One launch with the flag at `1`, owner-present, under the [tooling design](./pak-mapping-trace-tooling-design.md), sections 3 and 5.1 to 5.4. Steam build, GE-Proton11-11, with Caveman2Cosmos, loading a copy of a single-player save. **Profile:** the test profile (loader and automation module), not the owner's play profile. Every verdict here holds for that profile.

**Validity: the launch is valid.** The game took the edited ini (the `.bak` is the edited file), it was quit by the module, and the ini, saves and profile were restored `[observed]`. The game had also changed the owner's WorldBuilder quick save during the launch; the harness put it back `[observed]`.

**Rows: R1, W1, S2.** Flag 0 was not run: after R1 phase 1 is done with one launch.

| Row | Observation | What it means |
|---|---|---|
| R1 | With the flag at `1`, both snapshots (60 and 120 seconds into the game) list the six archives, one view each, at the sizes the files had on the day `[observed]` | The flag did not remove the views |
| W1 | The new ini holds the flag at `1` and is byte for byte the edited file `[observed]` | The write carried the value. It does **not** show that the engine read the key |
| S2 | All six views appeared between about 3.2 and 4.0 seconds after the process started; the old ini was renamed at about 4.0 seconds `[observed]`. No view is shown to have come after the rename | H3 open after phase 1. The rename is only an upper bound on when the game first handled the ini |

## Phase 2: the compatibility layer's log (2026-12-28)

One launch with the flag at `1` to the cold main menu, no save loaded, with Wine's file, section and server channels logged (design, sections 4 and 5.5). Same build, profile and stages as phase 1.

**Launch option.** It was edited by the owner for the one launch and put back by the owner; both states were compared byte for byte with the intended value in Steam's `localconfig.vdf`, which is also where the prior value was read from `[observed]`. Prior value, restored afterwards, with one machine path redacted:

```
WINEDLLOVERRIDES="version=n,b" PRESSURE_VESSEL_FILESYSTEMS_RW=<mods folder> VK_LOADER_DRIVERS_SELECT=*nvidia* PROTON_USE_WOW64=1 %command%
```

For the launch, `PROTON_LOG=1 WINEDEBUG=-all,+timestamp,+pid,+tid,+loaddll,+file,+virtual,+server` was put in front of it.

**Validity: the launch is valid.** The menu snapshot was taken, the game was quit by the module, the ini and profile were restored, and the log filter's result is complete (nothing under `incomplete`, every view tied to its archive) `[observed]`. The log was about 261 MB.

**Row: Q7** (`ini_open` is the edited file, `order` is `ini-first`). No earlier row of 5.5 applies: the menu snapshot holds the six at their run-day sizes, and each archive has exactly one view in the log, which is the view in the snapshot; none was unmapped until the game shut down after the quit `[observed]`.

### What the log shows

- The game process opens the edited `CivilizationIV.ini` and maps the whole file as a read-only section **before** it opens the first archive, on the same thread `[observed]`. The next open of the ini, and the start-up write, come after all six archives are mapped `[observed]`.
- **The first open is not the loader's** `[inferred]`: no source file of the loader or of these modules names this ini, and the loader reads its own configuration file. That it is the engine's own code is also `[inferred]`: the log does not record which module made a call. What supports it is that the ini is opened and mapped with the same calls and arguments as each of the six archives, on the game's thread, which agrees with the whole-file mapper FIX-003 describes.
- A mapped file is in the process's address space. That the engine parsed this key from it, and set the flag's byte, is not observed `[gap]`.
- So phase 1's `before-rename` follows from the rename coming late, not from the ini being opened late `[inferred]`.
- Each archive is opened once. The paths passed to the open call are relative and all in lower case (`art0.fpk`, `c2c0.fpk` and so on), while the files on disk are spelled `.FPK` `[observed]`. **Phase 3:** those names are shorthand; each path carries its folder (the base `Assets` folder or the mod's) `[observed]`.
- No timing figure is taken from this launch (design, section 2.2): only the order of lines is evidence.

### What stays open after phases 1 and 2

| Hypothesis | State |
|---|---|
| **H1** (a path or mode that misses the skip condition) | Open |
| **H2** (ini quirk) | "Wrong file" is not supported for this run: the game opened the edited file. A read quirk of this key stays open: no phase 1 or 2 observation shows that the key was parsed |
| **H3** (read after the archives are mapped) | **Unlikely, not excluded**: the order of opening the file is not the order of setting the byte `[gap]` |
| **H4** (not the engine's pak mapper) | Open: neither phase records which code made a view |

## Checkpoint: phase 3 is needed, form (a) (2026-12-28)

**Decision** (the orchestrator's, a planning decision; the permission entry is `civ4`): phase 3 is needed, as **form (a)**, reading the caller chain of the archive open in the executable.

**Reason.** The evidence of phases 0 to 2 does not locate the cause. The right ini is opened and mapped before the first archive is opened, yet all six archives are mapped once each and stay. What remains is whether the flag's value is set by then, and whether the code that maps these archives consults it. Both are questions about code. Form (b), a test module that logs each archive open's arguments and timing, would record what the phase 2 log already holds, and the flag word the engine passes between its own functions does not cross the import boundary such a module watches `[inferred]`.

**Next:** a phase 3 design, reviewed before anything is read.

## Phase 3: reading the caller chain (2026-12-28)

Form (a), under the [phase 3 design](./pak-mapping-trace-phase3-design.md) and permission entry `civ4`. Two readers: the second wrote its answers before opening the first's, then compared them. Nothing was run, patched or forced.

Binary-derived: Civ4BeyondSword.exe, GOG, PE TimeDateStamp 0x4a0c27e6, 2026-12-28. Addresses and code facts in this section are `[binary: GOG exe]` unless marked otherwise.

**Both readers reached the same cause: the engine maps the archives before it looks up the key.** The flag byte starts as "mapping on", every start-up archive is opened while it still holds that value, and the ini's value is stored afterwards. Nothing unmaps the views.

### What the code does

- **The byte** (`0xbbcf90`) starts at 1, "mapping on". One instruction stores to it (`0x4087ff`: 1 when the integer read is 0, else 0) and one loads it (`0x685e1b`). A store through a base register or a block write would not be found by the search used `[gap]`.
- **The read** is of section `CONFIG`, key `DisablePAKMemoryMapping`, default `0`, names compared without regard to case, value converted as a C integer (`1` gives 1; a word such as `true` gives 0). The object queried is the start-up ini object, loaded before the query (`0x40839f`) from the file the engine calls `CivilizationIV.ini`, or from an `ini=` argument. That this is the user's copy in Documents is `[inferred]`.
- **The order**, in the start-up function (`0x407ef0`): the ini is loaded; the file catalog init is called (`0x4084c6` to `0x412f80`), which opens the archives; only then is the key read (`0x4087c2`) and the byte stored. No path reaches the store without passing that call (direct branches; exceptions not modelled).
- **The route to the archives:** the catalog init, then each folder's `*.FPK` search loop (`0x68e040`), the pack open (`0x68df70`), the function that turns the byte into an open flag (`0x685df0`), the open function that holds the gate (`0x688bf0`), and the mapper core (`0x688e60`). The flag is computed at each open, not cached. **This search loop is the only live route.** A folder-scan function also holds a call to the flag function for an `.FPK` path, but that branch is unreachable: it depends on an argument every caller passes as zero, and nothing else points at the function.
- **The gate** maps only when the flag value 8 is clear, a buffer-size argument is 0 and the open mode is 1. The archive route passes 0 and 1, so the byte alone decides. With the byte at 0 nothing is mapped, on that route or by another call: the only other caller of the mapper core remaps an object that already has a view.
- **No other mapper in the executable:** `CreateFileMappingA` and `MapViewOfFile` are each called once, both in the mapper core (`0x688ed1`, `0x688ef5`), and neither the wide nor the extended forms are imported. No mapping function's name appears outside the import table. Two `GetProcAddress` calls take names that are not literals, and other modules were not read `[gap]`.

This agrees with the phase 2 log, and the log's archive-open lines add black-box support: one open per archive, folder plus lower-cased name, read access, and no second open by a folder scan `[observed]`; that they come from this route is `[inferred]`.

### The table's rows

Two rows of the design's section 3 apply, both confirming H3, and no other row:

- "Q3: the byte is read, or the flag word computed or cached, before the store".
- "Q3: the first archive mapping comes before the store".

| Hypothesis | State after phase 3 |
|---|---|
| **H1** (a path or mode that misses the skip condition) | Not confirmed: the live route computes the flag and passes the mode the gate covers |
| **H2** (ini quirk) | Not confirmed: the key is found and converts as written. The quirk is one of timing, which is H3 |
| **H3** (read after the archives are mapped) | **Confirmed** `[binary: GOG exe]`. The ini *file* is opened before the archives, as phase 2 saw; the *key* is looked up after them |
| **H4** (not the engine's pak mapper) | Against, as far as the code shows |

The table's outcome is a loader module that sets the byte before its first use. A byte set early **stays set only with the ini at 1**: with the key at 0 or absent, the later store puts 1 back and later opens map.

### What the Steam transfer shows, and does not

Windows of the GOG code, masked and hashed as CML-002 windows are, were searched for in the retained copy of the decrypted Steam code. Controls passed, and a rerun gave identical output. Binary-derived: Civ4BeyondSword.exe, Steam, PE TimeDateStamp 0x53869b61, 2026-12-28.

- **Shows** `[binary: Steam 2014]`, for matched windows only: the start-up stretch from the catalog call site (from `0x408927`) to past the store (`0x408c6f`), the ini load before it, the flag function (`0x6865d0`), the gate (`0x68962b`), the mapper core (`0x6896b0`), the pack open, the integer reader and the key lookup are the same code under the mask. No match contradicts a recorded address.
- **Does not show** the call order: call targets and data addresses are masked. That the catalog call reaches the catalog init, that no branch goes round it, which byte Steam stores and loads (here FIX-003's record is relied on), and the byte's initial value are `[inferred]`.
- **Unmatched:** the entry, find-first and path build of the folder's search loop (`0x68e040`), the only live route. The loop body and the region of the pack-open call match. Whether Steam's folder loader searches the same way is open. The matched window on the folder scan's `.FPK` test is of code that is dead on GOG and supports nothing.

### Budgets

Both readings used up their budgets. The first stopped at its limits, 30 functions and 10 call levels. The second stayed within the call levels (9) but read about 40 functions against its budget of 30.

### What stays open

- **Whether setting the byte early removes the views, and whether the game then runs properly.** The skip route has probably never run for the archives at start-up, and the code that consumes an archive stream was not read: code expecting a mapped pointer is possible, with no view and no read buffer `[gap]`.
- Load time and frame hitches without views, a long session, a large map load, and the address space actually regained.
- Whether later asset loads open archives again, by the second catalog init (called from `0x40e27a`) or the other caller of the pack open (`0x68e330`).
- The unmatched Steam parts and the masked operands above.

## Stage 1 fix test (2026-12-28)

Two launches with the test build of the module of the [fix design](./pak-mapping-fix-design.md), which acts at the catalog call and reads the key with the engine's own lookups. Steam build, GE-Proton11-11, Caveman2Cosmos, a copy of a large late-game single-player save (132 by 160), five turns by AI autoplay in each. Profile: loader, automation and the test module. Figures and lines here are `[observed]` unless marked.

### What is shown

| | Key at 1 | Key at 0 |
|---|---|---|
| Module's line | value 1, byte 1 before and 0 after | value 0, byte 1 before and after, nothing written |
| Archive views, watched from start to quit and in snapshots at load and after the turns | none, in any sample | the six, as in phase 1 |
| Art, in screenshots at load and after the turns | present | the same scene |
| Quit | clean | clean |

- **The fix works in both directions** on this setup: with 1 the archives are not mapped, with 0 the game behaves as before.
- The patch was applied and the module ran during start-up, before any view appeared. The byte read 1 at that point, which was `[inferred]` for Steam before.
- At load, the figures on screen were the same in both runs.

### Address space

| Bytes, or KiB for the `vm_` rows | Key at 1 | Key at 0 | Difference |
|---|---|---|---|
| Accessible below 4 GiB, 60 s | 1,514,528,768 | 2,789,343,232 | 1,274,814,464 |
| Accessible below 4 GiB, after the turns | 2,085,019,648 | 3,376,152,576 | 1,291,132,928 |
| `vm_rss_kb`, 60 s | 1,811,704 | 2,008,192 | 196,488 |
| `vm_peak_kb`, after the turns | 4,054,244 | 5,294,116 | 1,239,872 |

About the size of the six views (1,274,028,032 bytes) is saved, and the saving held through the turns.

### Timings, not controlled

One sample each. Another job's build checks ran during at least part of the run with the key at 1 and not during the other.

| | Key at 1 | Key at 0 |
|---|---|---|
| Start to the game loaded, polled every few seconds | about 39 s | about 59 s |
| Five turns | 606 s | 534 s |

Neither figure shows an effect of the flag. The owner wanted to make sure there was no massive drop or other negative impact, and called the figures encouraging; no further timing run is planned.

### Differences seen

- With the key at 1, the Python error log holds one `unidentifiable C++ exception` while the quick save was written during the load. The same failing line is in many kept logs of earlier runs without this module, so it is intermittent and not specific to the fix. Its cause is not known.
- After the five turns the two games differ slightly in gold and income. Whether two runs of one configuration would also differ was not tested.
- The resource manager's log holds the same messages in the same numbers.

### Not shown

A long session, a large map generation, GOG in the running game, turn speed under controlled conditions, whether crashes become rarer, use beside the minimap and latitude modules, and a comparison of game state beyond what is on screen.


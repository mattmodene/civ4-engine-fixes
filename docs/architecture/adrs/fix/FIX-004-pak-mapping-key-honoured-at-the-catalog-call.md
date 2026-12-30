# FIX-004: The Pak Memory-Mapping Key Is Honoured by Acting at the Engine's File Catalog Call

**Status**: Accepted
**Date**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))
**Supersedes**: FIX-003

## Context

The game is a 32-bit process and maps its art archives into its address space, which on giant maps runs out. Setting `DisablePAKMemoryMapping = 1` under `[CONFIG]` in `CivilizationIV.ini` did not remove the mappings, and FIX-003 deferred any fix until the cause was known. The trace is in the [findings note](../../../pak-mapping-trace-findings.md); two independent static readings reached the same cause.

**The cause** `[binary: GOG exe]`. The byte that switches mapping starts at 1, "mapping on". The engine's start-up function loads the ini, then initialises the file catalog, which opens and maps every archive, and only afterwards looks the key up and stores the byte. The key is read correctly, and too late. Nothing unmaps the views. On the Steam build the matched stretches are the same code under their masks; call order there is `[inferred]`, and the live test below agrees with it.

**Traps a first reading fell into.**

- **Removing the store of the flag byte does not disable mapping.** The byte starts at "mapping on", so removing the store leaves mapping always on. On Steam the initial value was `[inferred]` from the reading and was seen as 1 at run time `[observed]`.
- **The file manager's branch for an `.FPK` path by name is never taken** (GOG). The live route is the folder's `*.FPK` search.
- **The byte is the lever; the key's failure is timing.** A doubt that forcing the byte might not affect these archives, because the key sets the same byte and had no effect, does not hold. The gate is in the function that calls the mapper core and also requires a buffer size of 0; the flag function passes its value on as open flags.

**What was shown** `[observed]`, one Steam launch with the key at 1 and one with it at 0, with a test build, Caveman2Cosmos, one large late-game save, five turns each:

- With 1, no archive view from start to quit; with 0, the six views as before.
- About 1.27 GB less accessible address space in use below 4 GiB, at load and after the turns.
- The game loaded, played five turns, showed its art and quit cleanly in both.

## Decision

We will ship a module in the engine fixes that makes the key take effect as written.

1. **Where it acts.** It patches the one call from the start-up function to the file catalog init, so that a stub in the module runs first and then jumps to the original target.
2. **What it reads.** It reads the key from the ini object the game has just loaded, with the game's own section and key lookups and plain strings. It does not call the engine's integer reader, which takes engine string objects and, for an absent key, rewrites the ini file.
3. **When it acts.** Only when the key is present and its value is nonzero does it set the byte to "mapping off". With 0, an absent key or an absent section, the game behaves as it would without the module. It never forces the flag, and the engine's own later read and store run unchanged.
4. **Game data it writes.** The flag byte, only in the case of item 3, after checking that it reads "mapping on"; and the ini object's current-group field, which the section lookup changes and the module puts back.
5. **Verification before writing.** Every site it patches, reads an address from or calls is verified by a hashed window ([CML-002 in civ4-mod-loader](../cef/INDEX.md#citing-the-loaders-records)). On an unrecognised build, a failed window or an unexpected state it does nothing and logs why.
6. **Packaging.** One DLL of its own, `modules/pak-mapping` ([CEF-001](../cef/CEF-001-one-dll-per-fix-against-vendored-sdk.md)), for the Steam and GOG builds, in the engine fixes' release bundle. It has no option: once the module is on, the ini key alone decides. The module has run in game on Steam (2026-12-28) and on GOG (2026-12-29).

**Decided by the owner**, items 7 to 9, with the owner's words.

7. **Game-data writes** go through the loader's data-write functions, `data_claim` and `data_write` (SDK-001 item 11.8, ABI 1.7, and HOOK-001 item 9 in civ4-mod-loader; built in the loader). The flag byte is static data of the exe: the module claims it in `module_init` and writes it with `data_write`. The owner: "Is this something you think we'd use more often? If so, let's make it a loader feature now. Otherwise your recommendation is approved." The orchestrator answered yes: the loader had left such writes to modules while there was one consumer, the minimap, and this is the second. The repository's rule that no module patches memory by itself stays as it is. The current group lies in a heap object: it is written with `data_write` without a claim, so the loader checks that write but cannot claim its address. The owner approved the feature, a claim call and a write call, and the minimap's move to it: "Approved. For the minimap, we can just do a quick smoke test in Steam once we switch it over." The minimap's change was therefore to be covered on GOG offline only; it was later run there too (2026-12-29, FIX-001 ledger row 27).
8. **Classification** ([CEF-002](../cef/CEF-002-module-state-classification-and-multiplayer-policy.md)): `presentation`, `state = none`, with no comparison run. The owner: "We can ignore this. It should be presentation only and I'm not doing any multiplayer testing right now." It changes how archive bytes are read, not which; that rests on the reading and on what was on screen. After five turns gold and income differed slightly between the two runs; whether two identical runs would differ is not known, and it stays an open observation.
9. **Default:** off. The owner: "Off by default. Users can modify their ini themselves, or we can give them a UI to do it later." The orchestrator's reading, told to the owner: the ini key is the switch. The module is in the release bundle and active, so editing the ini is enough, and nothing changes while the key is 0 or absent. A player-facing setting may come later.

## Consequences

### Positive
- The ini key does what its name says, on the build tested.
- About 1.27 GB of address space is freed on the tested setup.

### Negative
- A patch of exe code and two writes to game data. The module makes both writes with the loader's `data_claim` and `data_write` (ABI 1.7). The loader that has them is in no public release, so a release of the fixes needs a loader release before it or with it. The minimap module needs the same loader: an older one refuses it, which leaves maps taller than 204 rows to crash as in the stock game. The loader reverts neither write, cannot claim the heap one and so detects no conflict on it.
- A long session with the flag set has not been tested. One large map generation with it has: a new 168 by 468 game on Steam (2026-12-28), on which no turn end is recorded. The stage 1 runs were two launches of five turns each on one large late-game save.
- With the key at 1 the engine takes a file-read route for its archives that it had probably never taken at start-up. Other consumers of a mapped view were not all read.
- The effect on speed is not known. In the one comparison, not controlled, the run without mapping reached the game sooner and took longer over five turns. The owner wanted to make sure there was no massive drop or other negative impact, and called the figures encouraging; no further timing run is planned.

## Alternatives Considered

### Alternative 1: A configuration instruction
**Description**: Tell players how to set the key.
**Pros**: No code.
**Cons**: No setting takes effect, because the key is read after the archives are mapped.
**Rejection Reason**: It cannot work.

### Alternative 2: Force the flag
**Description**: Change the byte's initial value, or patch its one load.
**Pros**: Smaller; needs no lookup of the ini.
**Cons**: Turns mapping off whatever the ini says.
**Rejection Reason**: The goal is that the ini is respected.

### Alternative 3: The module reads the ini file itself
**Description**: Set the byte at the loader's first safe point from our own parse of the file.
**Pros**: No patch of game code.
**Cons**: Copies the engine's rules for the ini path, `ini=`, duplicate keys and conversion, and can disagree with them.
**Rejection Reason**: The engine's own lookup is available at a 4-byte change.

## Spike and Verification Obligations

- Met on Steam with the test build: the six views disappear with the key at 1 and are unchanged with it at 0.
- Met: the loader's data-write functions are designed, recorded and built (ABI 1.7).
- Met: the module uses `data_claim` and `data_write` from the vendored build kit, verified off game.
- Met on Steam (2026-12-28), the writes through `data_claim` and `data_write` in game, with the release module (run folder `work/profile-runs/ef22-20261228`, Caveman2Cosmos, two launches) `[observed]`: the loader logged the claim of the flag byte (rva `0x00773440`, one byte). With the key at 1 the line was `byte-before=1 byte-after=0 ... wrote=0 reason=ini-disables group=restored` and no archive view was seen (687 watch samples, three snapshots); with 0 it was `byte-before=1 byte-after=1 ... wrote=nothing reason=ini-keeps-mapping group=restored` and the six views were mapped. No WARN or ERROR, and both games quit cleanly.
- Met on Steam (2026-12-28), same run: the release module beside the minimap and latitude modules (no module disabled).
- Met on Steam (2026-12-28), same run: a large map generation with the key at 1, a new 168 by 468 game, then WorldBuilder with all tiles revealed.
- Found at run time on Steam (`/proc/<pid>/maps`, the launch with the key at 1) `[observed]`: the two claimed words, this module's flag byte and the minimap's scale global, lie in private, file-backed `rwx` pages, so the loader's page rule for claimed writes accepts them.
- Met on GOG (2026-12-29), the release module in game (exe build `gog-4a0c27e6`, a development build of the loader, run folder `work/profile-runs/gog-20261229`, Caveman2Cosmos, two launches started by the owner from civ4ml-manager): the loader logged the claim of the flag byte (rva `0x007bcf90`, one byte). With the key at 1 the line was `byte-before=1 byte-after=0 ... wrote=0 reason=ini-disables group=restored` `[observed: run log]` and 60 samples of `/proc/<pid>/maps` showed no `.FPK` view `[observed]`; that launch made a new RapidRotatorEarth game, 136x452, beside the minimap and latitude modules. With 0 it was `byte-before=1 byte-after=1 ... wrote=nothing reason=ini-keeps-mapping group=restored` `[observed: run log]` and nine `.FPK` views, 1224 MiB with that launch's Caveman2Cosmos archives, were mapped `[observed]`; that launch stopped at the main menu and is the control for the watcher. Neither launch logged a WARN or ERROR, and both quit cleanly.
- Met on GOG (2026-12-30), a loaded save and two turn ends with the key at 1 (exe build `gog-4a0c27e6`, Caveman2Cosmos, played by the owner beside the minimap, latitude and performance modules): a large late-game save (132x160) loaded and ran for two turns. The line was `byte-before=1 byte-after=0 ... wrote=0 reason=ini-disables group=restored`, no WARN or ERROR was logged and the game quit cleanly `[observed: run log]`. `/proc/<pid>/maps`, read once the save was loaded, showed none of the nine `.FPK` archives mapped `[observed]`.
- Not covered on GOG: a long session, a 168x468 map, turn speed, crash frequency, and a game with no mod or with a mod that has no game DLL.
- Open: a long session; whether crashes become rarer and turn speed under controlled conditions (neither was measured); the large late-game save with the key at 1 on Steam in that instrumented run (it loaded the save with the key at 0).
- Each release build is verified on both exes before it is published.

## References

- [FIX-003](./FIX-003-pak-memory-mapping-lever-deferred.md), superseded by this record.
- [Findings note](../../../pak-mapping-trace-findings.md) and [fix design](../../../pak-mapping-fix-design.md).
- [CEF-001](../cef/CEF-001-one-dll-per-fix-against-vendored-sdk.md), [CEF-002](../cef/CEF-002-module-state-classification-and-multiplayer-policy.md).
- The loader's records on lifecycle phases, code modification and published signatures (HOST-002, HOOK-001, CML-002 in civ4-mod-loader), cited as the [CEF index](../cef/INDEX.md#citing-the-loaders-records) says.

## Metadata

- **Owner**: Project maintainer
- **Approved By**: Matt Modene (the maintainer), 2026-12-28

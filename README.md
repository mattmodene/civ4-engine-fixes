# civ4-engine-fixes

**Purpose**: Fix modules for the Civilization IV: Beyond the Sword engine, loaded by `civ4-mod-loader`, and per-mod adapters for fixes that need a particular mod's game DLL. The first release fixes an ini key that does not work (`DisablePAKMemoryMapping`), the whole-map minimap, which breaks on large maps, and the latitudes of map scripts that declare a row band.
**Last Updated**: 2026-12-30
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

**Status: alpha.** `v0.1.0` is the first release (see Release policy). Released under the MIT license.

**Linux with Proton or Wine only for now.** Every run in the game was on Linux: the Steam build through Steam, and the GOG build through Heroic. Native Windows is untested, and reports are welcome.

Not affiliated with Firaxis, 2K or any mod team. This repository contains no Firaxis or mod code, and no game or mod binaries.

## Installing

1. Download this repository's `civ4-engine-fixes-<version>.zip`, [civ4-mod-loader](https://github.com/mattmodene/civ4-mod-loader) `v0.1.0`, which loads the fixes, and [civ4ml-manager](https://github.com/mattmodene/civ4ml-manager), which installs both. Compare each download with the SHA-256 published beside it.
2. Unpack the loader and the fixes, and keep them where you unpacked them: the manager installs from those folders.
3. In the manager, make a profile that lists the loader and the fixes you want, and apply it. Applying the built-in profile `none` removes everything again.
4. Set the launch override. In Steam, the launch option is `WINEDLLOVERRIDES="version=n,b" %command%`. In Heroic, add the environment variable `WINEDLLOVERRIDES` with the value `version=n,b` to the game. Without it nothing loads and the game runs as stock.

The fixes are on by default, but the PAK memory fix also needs its key in the game's `CivilizationIV.ini` (below). The loader's own settings and its log are in the `civ4ml` folder beside the game executable: `civ4ml.ini` and `civ4ml-*.log`. The log says which fixes are active, and why one is not.

## The fixes

### The `DisablePAKMemoryMapping` key takes effect (`modules/pak-mapping`, FIX-004)

The game maps its art archives into its 32-bit address space, which very large late-game maps can exhaust. It has an ini key to stop the mapping, but looks the key up only after the start-up archives are already mapped. With this module the key works: the game reads those archives instead of mapping them.

To turn it on, set `DisablePAKMemoryMapping = 1` under `[CONFIG]` in `CivilizationIV.ini`, with the module installed and enabled (its default). The module has no option of its own, and nothing changes while the key is 0 or absent. It runs on the Steam and GOG builds; on any other build, or when a window does not verify, it patches nothing and logs why. It needs a loader with module SDK ABI 1.7.

- **Tested:** run in game on Steam on 2026-12-28 and on GOG on 2026-12-29, each with the key at 1 and at 0. On GOG with the key at 1, a large late-game save was loaded and played for two turns on 2026-12-30, with no archive mapped.
- **Not tested:** a long session with the key set. Whether crashes become rarer, or turn speed changes, has not been measured.

### Minimap (`modules/minimap`, FIX-001)

The engine's whole-map minimap crashes on maps taller than 204 rows and corrupts wide ones. The module takes over the engine's minimap create and fill functions on the Steam and GOG builds (an unrecognised build is disabled and the stock minimap runs) and draws the whole grid itself, with its own lightmap maths, change-skipping cache and per-build gate. A texture beyond the engine's own limit is made by calling the engine's routines itself or, when that route is not ready, by the scale route. It handles maps of up to 510 plots a side; on a larger one the minimap stays blank. It is on by default. It needs a loader with module SDK ABI 1.7.

- **Tested:** in game on Steam and GOG `[observed: owner, confirmed 2026-12-30]`, loaded saves on large maps included, and natively against a fake engine and by the loader-hosted suite. Recorded in detail on Steam: tall maps (208, 300 and 400 rows) rendered cleanly, the overlay-alignment test passed on every size tried, and the 52,000-plot regeneration cost was inside the owner's budget. The unmodded game rests on the owner's report of an early run that worked, with no log, date or store.
- **The scale write:** the form that writes the engine's scale value through the loader ran in game on Steam on 2026-12-28, on a 168x468 map (FIX-001 ledger row 27), and on GOG on 2026-12-29, on a new 136x452 game.
- **Open, as FIX-001's ledger records:** reading the capability `map-rows/1` in game (row 26), and the change of a band of the minimap under an anti-aliasing reset, which the owner accepted for row 24 and whose cause is a `[gap]`.

### Latitude (FIX-002)

An adapter for Caveman2Cosmos and one for stock Beyond the Sword, over a shared core, apply a map script's declared row band to a plot's latitude. The Caveman2Cosmos adapter needs a loader with module SDK ABI 1.6 and the stock adapter 1.3.

- **Tested:** in game on Steam and GOG `[observed: owner, reported 2026-12-29]`. Parity, cold load, saves, the multiplayer policy and the stock-game probe passed. The Caveman2Cosmos adapter, which locates its site through your PDB map, ran in game on Steam on 2026-12-22, with the map and without it, and on GOG on 2026-12-29, on a new game with the map.
- **Open, as FIX-002 records:** World Builder and scenario starts, a joining network client, the capability's withdrawal during play, a gamestate module without the gate bit, and, for the Caveman2Cosmos adapter, climate parity and the stand-down paths other than a missing map.

## Why this exists

This project fixes and patches defects in the Civilization IV engine and in the game DLLs of mods, and documents what was found. The maintainer's permission for this work states its purpose as "Never for commercial purposes, or to remove the need to own a legitimate copy of the game." If the rights holder of the game, or the team of a particular mod, objects to this kind of work, the work stops for that software and the maintainer is told. The permission to work on a mod's game DLL is per mod: an objection from one mod's team ends it for that mod only.

## What it is

`civ4-engine-fixes` holds the fixes themselves, as modules for the sibling project `civ4-mod-loader`. It provides:

- **Fix modules** under `modules/<id>/`: fixes that work under every mod because they touch only the game executable or the boundary between the executable and the mod's game DLL. `pak-mapping` makes the ini key `DisablePAKMemoryMapping = 1` take effect, so that the game reads its art archives instead of mapping them into its address space. `minimap` draws the whole grid itself, in place of the engine's minimap.
- **Per-mod adapters** under `adapters/<mod>/<id>/`: fixes that must reach into one mod's game DLL. Each adapter names the mod builds it identifies and the symbols it needs, and is disabled for any build it does not recognise.
- **Root-cause write-ups** under `docs/`, in our own words, for each defect.
- **The repository also holds** architecture records (ADRs under `docs/architecture/adrs/`, one folder per scope prefix: `cef/`, `fix/`, `aut/`), hashed signatures, the agent-automation module (a separate developer package, never part of the fixes bundle), and the build: a Makefile, the loader's pinned toolchain, build macros and gates vendored hash-verified, the compile-in signature table, native tests and the no-bytes gate.

The project builds against a vendored copy of the loader's SDK header, pinned to a loader release with its source and SHA-256 recorded and checked at build time. It depends on the loader at build time only; at run time it depends on the loader's ABI version.

Sibling project: `civ4-mod-loader` (the loader).

## Layout

Layout: `docs/` (architecture records and the minimap root-cause write-up), `signatures/` (committed hashed signatures, `*.sighash`, grouped by image, and the loader's windows under `signatures/loader/`), `vendor/` (the loader's build kit: the SDK headers, build support, gates, fix kit, signature-table library and generator, pin verifier), `Makefile`, `mk/`, `tools/`, `lib/` (the latitude library, the PDB-map gate and the DLL identity reader), `modules/` (`pak-mapping`, `minimap`, `reset-trace`, a test-only module, and `automation`, the developer package), `adapters/` (the latitude adapters for Caveman2Cosmos and stock Beyond the Sword), `harness/` (the agent test harness) and `tests/`.

- `modules/<id>/`: mod-agnostic fix modules (`pak-mapping` and `minimap` are the fixes; each has a `core/` of portable, unit-tested code).
- `adapters/<mod>/<id>/`: per-mod adapters.
- `vendor/loader/`: the pinned loader build kit (CML-005: the SDK headers, build support, gates, fix kit, signature-table library and generator, pin verifier), with the source commit, the kit version and the SHA-256 and role of each file in `pins.txt` (CEF-001 items 3 and 6); the build recomputes every hash.
- `mk/`, `tools/`: this repository's own build pieces and gate tools; the compile-in signature tables are this repository's set lines (`mk/sigtable.mk`) over the kit's generator and lookup, and what every module needs (log lines, self-disable, DLL entry point) is the kit's fix kit (`vendor/loader/lib/fixkit/`).
- `tests/`: the tests of the tools and gates (`tests/tools/`), the gate fixtures, which are the loader's vendored ones (`vendor/loader/tests/gates/`), the native tests of the modules and `lib/` (`tests/minimap/`, `tests/identity/`, `tests/latitude/`, `tests/c2c-latitude/`, `tests/bts-latitude/`, `tests/automation/`) with the fake loader `tests/fixkit/fakehost.h`.
- `harness/`: the agent test harness (`harness/civ4-test`, for developers and agents, not part of any release). It installs nothing: it is a client of civ4ml-manager's profile command line, writes a test profile for a run, applies it, launches the game, collects logs and re-applies the profile that was applied before. A test build is a separate `kind=test` stage (`make stage-test`) that only such a test profile may list (CEF-006, CEF-007).
- `docs/` (exists): architecture records and root-cause write-ups.
- `signatures/` (exists): hashed signatures for the engine sites the fixes need.

## Latitude adapters in multiplayer

The latitude adapters (`adapters/c2c/latitude/`, `adapters/bts/latitude/`) change a game rule, so the loader decides per game whether they run (FIX-002 item 8; CEF-002 item 3):

- **Single player and hotseat:** they run by default. No `multiplayer` key is needed.
- **Network and play-by-email games:** they keep the game's own latitudes unless you set `multiplayer=on` in their section (`c2c-latitude` or `bts-latitude`).
- **Game type unreadable:** they stay inert unless `multiplayer=on` is set.
- **With `multiplayer=on`:** every player needs the same adapter, the same configuration and the same map script.
- **World Builder files:** they lose the rows, so stock latitudes apply (FIX-002 item 7).

`c2c-latitude` finds its function and row member in the PDB map of your installed Caveman2Cosmos DLL, which civ4ml-manager generates when you apply a profile. Without a matching map (no PDB beside the DLL, or a map for another build) the module logs why, stands down and leaves latitudes stock.

Each adapter's README has the detail, and its `AUTHORISATION.md` names the maintainer's authorisation for the DLL work.

## Hashed signatures

Where a patch must find code in a build of the game or of a mod, it identifies the code by a hashed signature: a mask plus a hash over each byte window. No bytes of the game executable or of a mod's DLL appear in this repository. The raw bytes a signature was made from stay on the machine of the person who made it.

## Development

The single command surface is the `Makefile`: `make check` from the repository root is the full gate (needs GNU make, bash, curl, tar, xz, sha256sum, timeout (coreutils), git and python3, and for the native tests a host clang++ or g++ with its AddressSanitizer and UndefinedBehaviorSanitizer runtimes; the llvm-mingw compiler it uses is pinned in `vendor/loader/toolchain.lock` and fetched and verified on demand, never taken from the system). The full gate also needs checkouts of civ4-mod-loader, civ4ml-manager and [civ4-debug-tools](https://github.com/mattmodene/civ4-debug-tools) beside this one. `make help` lists the targets; the commands are described in [AGENTS.md](./AGENTS.md) under Commands. The no-bytes gate, which keeps game and mod bytes out of the repository (CML-002), has its rules in [docs/nobytes-gate.md](./docs/nobytes-gate.md).

## Release policy

The first release is tagged `v0.1.0`. Before that tag, this repository's git history gets a one-time squash; after it, published history is never rewritten. This is CML-001 item 8 in civ4-mod-loader, applied here.

## Security

What is injected into the game and what is trusted: [SECURITY.md](./SECURITY.md).

## Contributing

Issues, discussions and validation reports are welcome; pull requests and third-party code are not accepted. See [CONTRIBUTING.md](./CONTRIBUTING.md).

## License

MIT. See [LICENSE](./LICENSE).

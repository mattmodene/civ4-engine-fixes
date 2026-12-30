# Latitude Trigger Points and the Python Bridge in Game (Spikes L1 and L2)

**Purpose**: Spikes L1 and L2 of FIX-002, and the Python-bridge probe: when the exe calls into the game DLL's map functions for a new map and for a loaded save, whether the map script's row functions can be called from C at those points, what is readable there, and the rule a loader must follow before the game's own Python start-up. The input to FIX-002 decision item 4.
**Last Updated**: 2026-12-03
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Method

The spikes used a test-only loader module (civ4-mod-loader's map-trace module, built by a separate target and never by the release build). It interposed the exe's calls into five game-DLL exports (the map's `init`, `reset` and `setupGraphical`, and the map generator's `generateRandomMap` and `addGameElements`) and the exe's call into the DLL's `DLLPublishToPython`. Before and after each call it logged one line. After some of them it ran a probe: it published a stand-in `civ4ml` Python module, read the grid, the wrap flags, the world size, the latitude range and the custom map options through the game's Python API, called the map script's `getLatitudeBottomRow` and `getLatitudeTopRow` from C, and armed a witness that logged the first Python call of the plot latitude getter after each probe.

The maintainer played the session on the Steam build with Caveman2Cosmos on 2026-12-02. They started a Custom Game on the Flexible Space script (Giant world), saved it, quit to the menu and loaded the save, all in one process. Everything below comes from the loader's collected log and the game's own Python logs. No debugger was attached, no game code was read, and no byte of any binary is reproduced here. The test module was removed afterwards and the release files were put back, hash-verified.

The game DLL in the session was a local build from the maintainer's fork of C2C, which implements the row functions itself (the [C2C coverage read](./latitude-coverage-c2c.md) identifies it). That does not affect the results below: they concern when the exe calls the DLL and what Python can read, not how the DLL computes latitude.

Evidence labels are those of the [project hub](./architecture/adrs/cef/INDEX.md#evidence-labels). Everything here is `[observed: in-game, 2026-12-02]` unless marked otherwise.

## The first launch: the probe broke the game's Python start-up

The first launch with the module failed, and the failure produced a design rule.

- **What happened.** C2C's start-up path code could not encode a path: "no codec search functions registered". So its mod-directory setting was never assigned, and every later window event raised an error popup. The game ended without the loader's exit hook.
- **Cause.** The probe ran right after `DLLPublishToPython` returned. That is before the game has run any Python of its own. The probe encoded the map script's name with an error handler, which goes through Python's codec registry. Python 2.4 sets the registry up once, on the first lookup. If the `encodings` package cannot be imported then, it records the failure and never retries. So the probe's lookup was the process's first. It came too early, and it left every later encode in the process broken. This step is `[inferred]` from how Python 2.4 behaves. The rerun below confirms it.
- **The rerun.** The probe was rewritten to make no codec lookup (no encode, decode, `unicode()` or `repr` of text) and to log whether `encodings` was imported. On the rerun, `encodings` was not imported before the probe, and was still not imported after the probe at that point. Every later probe, from the first map event on, found it imported. The game's Python logs held no traceback and no codec error, and C2C set its mod directory. Other loader files also changed between the two launches, so this is a differential confirmation, not a test of a single variable.

**Rule.** Loader code may publish its Python module when `DLLPublishToPython` returns. That needs only the interpreter's C API and plain ASCII byte strings. It must not run Python that can reach the codec registry before the game's own Python start-up has run. That includes any call into game or mod Python, which encodes and imports freely. A test can tell the two states apart without itself reaching the registry: check whether `encodings` is in `sys.modules`, which is a plain dictionary lookup.

## New map (L1)

The exe's calls for a new game, in order:

1. `CvMap::init`, with no init data.
2. `CvMapGenerator::generateRandomMap`.
3. `CvMapGenerator::addGameElements`. The first Python read of plot latitude happened inside this call.
4. `CvMap::setupGraphical`.

- **No reset.** The exe made no call to `CvMap::reset` for the new map. Any reset the DLL makes inside `init` is invisible at the exe boundary.
- **No earlier map call at start-up.** The exe made no map call at all between start-up and the new game.
- **After `init` returns:**
  - The map script is loaded.
  - Both row functions answer from C, on the game thread (bottom 0, top 87).
  - The grid (132 x 160), the wrap flags, the world size, the latitude range (-90 to 90) and all five custom option values are final.
- **Ordering.** That point comes before `generateRandomMap` begins, so before every latitude read the generation makes, in the DLL or in Python.
- **`setupGraphical` returns** with the same values.

## Loaded save (L2)

The exe's calls for a load, in order:

1. `CvMap::reset`, with init data set.
2. `CvMap::setupGraphical`, about four seconds later.

- **No `init`.** The exe did not call `CvMap::init` for the load.
- **After `reset` returns, the map is empty:**
  - grid 0 x 0, no plots, no custom options;
  - the DLL's row getters answer "none";
  - no map script is loaded, so the row functions cannot be called.

  Reset therefore runs before the save's map is read, and nothing can be pulled there.

> **Correction.** Step 1 above was the teardown of the generated game at quit-to-menu, not a step of the load: the game's network log tears down 30 ms before that `reset`, and the load starts 2.6 s after it. The load's own `reset` runs inside the game DLL, from the map's `read`, and is invisible at the exe boundary. A cold load (launch, then Load Game) makes no exe `reset` call at all, only `setupGraphical`. "Reset therefore runs before the save's map is read" is true only in the sense that the previous game's teardown precedes the next load. See FIX-002 item 4 (Lesson: a load does not need a `reset`).
- **After `setupGraphical` returns, the values equal the generation's.** The grid, the plot count, the wrap flags, the world size, all five custom option values, the DLL's own rows and the map script's answers (0 and 87) all match.
- **Python reads.** No Python read of plot latitude happened between the reset and `setupGraphical`.
- **DLL reads.** Reads the DLL makes inside its own save-reading code are not visible to this probe `[gap]`.

## Limits of these runs

- **Cold load** (observed 2026-12-03: it made no `reset` call; see the correction above). The load ran in the same process as the generation, so the map script module may have stayed imported from the generation. A load as the first action after launch was not observed. Neither was the probe's path that imports the map script by name when it is not loaded. The engine-side values (grid, options, wrap) were cleared by the reset and re-read, so their equality holds whatever happened to the script module.
- **Other paths.** These were not run: Play Now, a scenario or World Builder start, regenerating the map, and a network load.
- **The shipped DLL.** The shipped C2C DLL, which has no row functions of its own, was not run.
- **Option meanings.** Which custom option holds which setting was not checked.

## What this gives FIX-002

- **Generation pull.** The pull for a new map hangs off the return of the exe's call to `CvMap::init` with no init data. A design keyed on `reset` alone would miss the new-map path on this exe.
- **Load pull.** The pull for a load hangs off the return of `CvMap::setupGraphical` when it does not close a new map (corrected 2026-12-03; it first read "after a reset that carried init data", which holds only for a load that follows a teardown). The reset is where the cached rows are cleared, never where they are read.
- **`setupGraphical` fires on both paths.** Pulling again there after a generation re-reads the same values on this evidence, so the second read can serve as a check on the map script.
- **Early calls are refused.** The bridge must refuse any call into map-script Python before the game's Python start-up has run. The map events are the first moments at which the observed state allowed one.
- **CMS-008's loader-side gap.** This is the check in civ4-map-scripts that the grid size and the options can be read at load. It passed on the observed path, and the cold-load path is still open.

## Related

- [FIX-002: Latitude delivery](./architecture/adrs/fix/FIX-002-latitude-delivery.md)
- [C2C game DLL coverage read (Spike L3)](./latitude-coverage-c2c.md)
- [Stock game DLL latitude read (Spike L4)](./latitude-stock-bts.md)
- [Parent: docs](./INDEX.md)

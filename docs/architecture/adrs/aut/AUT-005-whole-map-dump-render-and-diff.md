# AUT-005: The Whole-Map Dump, Render and Diff: a Read-Only Console Dump to a Versioned JSON, a Byte-Deterministic Standard-Library PNG, and a Plot-by-Plot Diff

**Status**: Accepted
**Date**: 2026-12-14
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

## Context

Every route that puts a game into a known state (AUT-002's loads, AUT-003's new game) and every fix whose output is the map (FIX-001's minimap, FIX-002's latitude) needs one thing the game does not give: a record of the whole map that two runs can be compared on. CEF-005 (item 21) decided that the map picture is drawn in harness Python from a read-only dump and that no picture code goes into the DLL; the design work that preceded it named three ways to get a picture of a map, and this record holds the one that was built, its schema and its rules, so that they are not only in the code.

Three needs meet in it:

- **A load or a new game must be judged by what the game holds**, not by what a route reports (AUT-002 Decision 5). `await-load` needs an equal-or-not verdict between the map a run meant to load and the map the game now has.
- **A map must be comparable across runs and builds**: the same save, loaded twice, or the same script on two builds of a module, must give the same record, byte for byte, or the difference must be named plot by plot.
- **A person must be able to see the map**, including where it wraps and where the latitude bands change, without an image library, a game window or a display. The tool is a client of the loaded game's console and of nothing else.

What the engine offers: the game's Python reads every plot (`CyMap().plot(x, y)` with `getPlotType`, `getTerrainType`, `getFeatureType`, `getBonusType`, `getImprovementType`, `getRouteType`, `isNOfRiver`, `isWOfRiver`, `getOwner`, `isStartingPlot`) and each row's latitude (`getLatitude`), all reachable from AgentRepl's read-only console. Each request runs under the game's in-game execution budget (at most 10 s), so a large map cannot be read in one request. The game's seed is not readable: the RNG getters are refused by the console's read-only check, rightly, because reading them advances the game's RNG.

## Decision

We will draw the map from a read-only dump of the loaded game, in three harness tools that use the standard library only, run as `civ4-test spike mapdump`, `maprender` and `mapdiff` (`harness/map_tools.py`; the modules are `map_dump.py`, `map_render.py`, `map_diff.py` and `map_png.py`). No picture code goes into the DLL, the module or the loader (CEF-005 item 21).

1. **`mapdump` is read only and never asks for write mode.** It reads the loaded game through the AgentRepl console, a few rows per request, and every request passes civ4-debug-tools' read-only check (no `#@ write`, only `get*` and `is*` calls, no import). A request the game's budget refuses or answers short is asked again with half the rows, down to one row; a row that fails alone is an error. With no game answering it stops with exit 12. It never overwrites a file and never writes inside a git work tree.
2. **The dump is a versioned JSON, schema `civ4-map-dump`, version 1.** Header: `label`, `mapscript`, `mod_era`, `buildings`, `grid` (`w`, `h`), `wrap` (`x`, `y`), `seed` (`value` and `source`: `declared` when the caller gives it, `unreadable` otherwise), the name `tables` the plot indexes point into (`plot`, `terrain`, `feature`, `bonus`, `improvement`, `route`) and `fields`. Body: `row_lat`, the latitude the game reports for each row, and `rows`, per row `y` (0 is the southern row, as in the game) one cell per plot of nine integers in `fields` order: `plot` (0 peak, 1 hills, 2 land, 3 ocean), `terrain`, `feature`, `bonus`, `river` (bit 1 `isNOfRiver`, the plot's south edge; bit 2 `isWOfRiver`, its east edge), `improvement`, `route`, `owner` (-1 none) and `start`. A name field holds an index into its table, -1 for none (a terrain is never -1). A reader refuses another schema or version, and a file whose rows are not `w` cells of nine integers, as unreadable (exit 2). A change of the fields or of their meaning is a new version, never an edit of version 1.
3. **The dump is deterministic.** No timestamp; keys in sorted order; one line per row; ASCII only. The same map gives the same bytes. How long the dump took is not in it: it goes to a sidecar `<name>.timings.json` and to the console (the figures of spike S9).
4. **`maprender` draws the dump as a PNG that is byte-deterministic.** North is up (the dump's row 0 is the bottom), `k` pixels per plot (1 to 32; a picture over 64 million pixels is refused), with toggleable layers (`terrain`, `plot`, `feature`, `bonus`, `improvement`, `route`, `owner`, `river`, `start`, `lat`, `wrap`; `--layers all` or `none`), a legend, and a fixed palette (a terrain or feature the table does not know gets a colour from the CRC-32 of its name, so a mod's own terrain is the same colour every time). The PNG writer is the standard library's `zlib` and `struct`: the signature, IHDR, one IDAT and IEND and nothing else (no `tIME`, `tEXt` or other ancillary chunk), filter 0 on every scanline, and a fixed compression level, window and memory level. The same dump, options and `k` give the same bytes on one machine; across machines the bytes differ only if the installed zlib compresses differently, and the pixels never do.
5. **Wrap seams are drawn, not hidden.** The `wrap` layer draws a cyan line on the left and right edges of a map that wraps in x and an orange line on the top and bottom edges of one that wraps in y, and a flat edge has none. `--margin N` also draws N plots of the opposite side beyond each seam, faded, so what continues across a seam is visible; the wrapped copy is read from the dump's own rows, never from the game.
6. **Latitude bands are drawn from the latitude the game reported.** The `lat` layer draws a dashed line where the derived climate zone changes between two rows: red between temperate and polar (latitude above 66.5), yellow between tropical and temperate (below 23.5). The zones come from `row_lat` through `row_census.derive_zone`, the function the row census uses, so the picture and the census cannot disagree. The latitude is the game's report at x = 0 of each row, which is the value a latitude adapter replaces.
7. **`mapdiff` compares two dumps plot by plot and says so in its exit code.** Fields that index a name table (terrain, feature, bonus, improvement, route) are compared by name, so two dumps whose tables number the same names differently are equal; `plot`, `river`, `owner` and `start` are compared as the numbers they are. The header counts too: a different wrap flag, map script, mod era or two declared seeds that differ are reported as `DIVERGED header` lines. It prints per-field counts, the first differing plot of each field and `RESULT: EQUAL` or `RESULT: DIVERGED`, optionally writes the counts as JSON (schema `civ4-map-diff`) and a difference picture (a same plot is dark, a plot differing in one field has that field's colour, one differing in several is white). Exit codes: **0** equal, **1** differs (a plot or the header), **2** an unreadable dump, grids of different size (a plot-by-plot diff needs one size) or bad options, **5** a file error. The same two dumps always give the same picture bytes and the same counts.
8. **`await-load` uses the same comparison.** Its fresh dump (`map_dump.take_dump`, read only) is judged by `map_diff.compare` over every field against the dump of the save the run meant to load (`--expect`, made by `mapdump`): equal in every plot and in the header is `loaded`, anything else, or a grid of another size, is `wrong-game` (AUT-002 Decision 5). The load route never decides its own success.
9. **Output goes where it cannot do harm.** A relative `--out` goes under the harness output root (`map-dump/`, `map-render/`, `map-diff/`), never inside a git work tree and never over an existing file; the dump and its timings sidecar are published new or not at all.

## Consequences

### Positive

- A load, a new game and a fix's effect on the map are judged by the same record. The same map is the same bytes, so equality is a hash and a difference is a list of plots.
- No game window, display, image library or write mode is needed: the dump is the console's read-only calls, and the picture is arithmetic. The tools run on a machine with no game, over dumps made earlier.
- The picture shows the two things a map generator for this project gets wrong most easily, the wrap seams and the latitude bands, and draws them from the game's own numbers.
- The schema is versioned and refused loudly when it does not match, so a later field is a new version and old dumps stay readable by the version that wrote them.

### Negative

- It is the game's data, not the game's picture. It cannot show how the engine draws a plot (lighting, terrain art, a rendering fault, space terrain), and nothing in it can detect a rendering defect. That is what CEF-005 items 38 to 40 add (Alternative 1).
- The read costs time: rows per request are bounded by the in-game budget, and a large map takes many requests (spike S9 holds the figures; the sidecar records every request). A dump of a map being changed by the game is not of one state; `await-load` re-reads when `game_epoch` moves while the map was read.
- The seed is not readable, so a dump says `unreadable` unless the caller declares one, and the diff compares declared seeds only when both dumps have one.
- The determinism of the PNG bytes holds on one machine. Across machines a different zlib can change the bytes while the pixels stay equal, so a byte comparison of pictures is valid only on one host, and a cross-host comparison must decode the pixels or compare the dumps.
- The nine fields are what the map holds that the harness reads today; a thing not in them (city, unit, culture, plot yield, visibility) is invisible to the diff. Adding one is a version change.
- The render's palette is ours, not the game's: a plot's colour tells the class, never what the player would see.

## Alternatives Considered

### Alternative 1 (design option 3A): camera tiles, stitched in harness Python
**Description**: drive the game's camera over the map through the console (orthographic, one zoom, interface hidden), grab a window picture at each stop and stitch them.
**Pros**: it is the engine's own rendering, so it shows what the player sees, including terrain art and space terrain, which a data render in our palette cannot.
**Cons**: it needs write mode, a display and a game window; it takes minutes for a map (176 stops, about 12.5 minutes for an 84 by 128 map), changes the game's state and has to restore it, and it is not deterministic (lighting, animation and streaming vary), so two captures cannot be compared for equality.
**Status**: Built as a second, complementary picture: CEF-005 items 38 to 40 (`civ4-test spike mapshot`). It is observed evidence of how the engine drew the map, and not a data record. It is not a substitute for this record: the dump stays the deterministic record the loads are judged by.

### Alternative 2 (design option 3B): a render-target capture from the game's Direct3D 9 device
**Description**: read the frame or a whole-map render target from the device the game draws with, from a hook in the loader's `d3d9.dll` proxy.
**Pros**: the engine's own pixels without a camera walk, with no change to the game's state, and quick.
**Cons**: it needs a hook on an exe-owned COM interface (the device), which the loader's SDK does not offer: the exe-owned interface vtable hook is a deferred, appendable primitive (SDK-001 item 4 and item 11.12, and HOOK-003 rank 2, in civ4-mod-loader: out of scope there), so the work is a loader change first, and then module code that reads GPU memory inside the render path, which is the riskiest place in the game to be wrong. Under DXVK and Wine the device's behaviour is a further unknown `[inferred]`.
**Rejection Reason**: it needs a primitive the loader defers, for a result that alternatives 1 and 3 already give in two halves, and it adds picture code to the DLL that CEF-005 item 21 keeps out.

### Alternative 3 (design option 3C, chosen): a read-only console dump, drawn and diffed host-side
This record.

### Alternative 4: a native dump written by the module
**Description**: the module reads the plots through the engine's own structures and writes the file.
**Rejection Reason**: it needs the exe's layouts, which are binary-derived and per build, where the console's published Python reads the same plots with no inspection of the exe; and the module's import allow-list is empty by design (no file import), so the file would have to leave through the console anyway.

### Not proposed
An image library or a third-party PNG writer (the harness is standard library only at runtime), a timestamp or the dump's duration in the dump (it would make two dumps of one map differ), and reading the seed through the RNG getters (it advances the game's RNG).

## Spike and Verification Obligations

- **Held by tests** (`tests/harness/test_map_tools.py`): the request is read only and Python 2.4 clean and passes AgentRepl's check; the dump round-trips and its text has sorted keys and one line per row; a file that is not this schema is refused as unreadable; a budget overrun halves the rows and a cut-off reply is asked again; the PNG holds no timestamp or text chunk; rendering twice gives the same bytes for every layer set; the seams and the latitude band lines sit where the flags and the derived zone put them, and a flat edge has none; tables are compared by name, not index; grids of different size are refused; the diff picture is byte-stable; and the commands reach their entry points through the driver with their exit codes.
- **Not observed**: the dump's timing on a large live map is spike S9's to record (the sidecar holds it); the cross-machine PNG bytes (different zlib builds) have not been compared.
- **Accepted by the owner on 2026-12-15.** It is written as built; its choice of the data picture over a render-target capture was the decision reviewed.

## References

- Depends on [CEF-005: The Agent-Automation Module: Absent from the Owner's Play Profile, Released Only as a Separate Developer Package](../cef/CEF-005-agent-automation-module-separate-developer-package.md) (item 21, which places the picture in harness Python and cites this record; items 38 to 40, Alternative 1 here).
- Related to [AUT-002: Loading a Named Save](./AUT-002-loading-a-named-save.md) (Decision 5, the `await-load` verdict that decision 8 here supplies the comparison for).
- Related to [AUT-003: The Unattended New Game](./AUT-003-unattended-new-game.md) (a new game's map is not reproducible by seed, so a pair that needs the same map compares dumps).
- Related to [AUT-001: The Menu Console Pump](./AUT-001-menu-console-pump-driven-from-the-loader-tick.md) (the console the dump is read through).
- Depends on the loader's records, cited by identifier: SDK-001 (item 4 and item 11.12) and HOOK-003 (rank 2) in civ4-mod-loader. They decide that the exe-owned interface vtable hook is deferred, which is what Alternative 2 would need; they are not reachable from this repository, so what this record relies on is summarised in that alternative.
- Related to [AUT-004: The Run Lifecycle](./AUT-004-run-lifecycle.md) (the run that takes the dumps).

## Metadata

- **Owner**: Project maintainer
- **Approved By**: Matt Modene (the maintainer), 2026-12-15 ("Thanks! Everything's approved.")

# Latitude Coverage Read of the Caveman2Cosmos Game DLL (Spike L3)

**Purpose**: Spike L3 of FIX-002: every site in the Caveman2Cosmos `CvGameCoreDLL.dll` that computes latitude, whether it reaches the latitude computation through a detourable function or carries an inlined copy, each site's disposition, and the set of detours that covers every rule-relevant site. The coverage-gate input (decision D5) for the C2C latitude adapter.
**Last Updated**: 2026-12-22
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Permission and method

Work on this DLL rests on the maintainer's Civilization IV permission of 2026-11-28, extended the same day to mods' game DLLs (CEF-003 item 7). The permission's purpose is never commercial and never to remove the need to own a legitimate copy of the game (entry `civ4`), and it lapses for this mod if the mod's team objects.

The read was static, on local copies of the DLL and its PDB kept outside every repository; neither file is in any repository. No process was attached to. No DLL code is reproduced here: instruction shapes are described in words, and the one window is published only hashed. The mod's published source was read to orient, never copied; where a sentence rests on it, it says `[source]`.

Evidence labels: `[binary: <build>]` is read from the DLL's code or its PDB; `[source]` is the mod's public repository; `[inferred]` is reasoned from the rest. Nothing here is `[documented]`.

## The builds read

Two builds were read. Both PE files carry the plain sections of a VC7.1 link (no `.bind` section, no protection stub) [binary: both builds].

| | r11687 shipped | Locally installed |
|---|---|---|
| What it is | The DLL the mod ships at SVN revision 11687 | A local build from the maintainer's fork of the same revision, carrying the earlier source-level latitude change (it defines the row-range functions on the map) |
| PE `TimeDateStamp` | 0x6AF40FB9 | 0x6B0A77C6 |
| File size | 10,305,536 bytes | 10,305,536 bytes |
| File SHA-256 | d62b6fd4d13cbdbc6a28a5757ff46f500940c8bdfef5ef94a341c504943b794d | 92d76dba1643a5dedec79e253f9a6bb14a6e8b5be074f80f738434774a51e36c |
| CodeView GUID, age | 54ACA6CD-5547-4BD9-B332-2C9C23D82EEC, 1 (the PDB itself is at age 2) | FDE2EFEB-5542-4B65-B661-5A8AFA72BCCE, 1 |
| Object paths in the PDB | the upstream build tree, `Build\Release` | the fork's tree, `Build\Release` |

The adapter targets the shipped build; the installed build is a fork build and is never an adapter target (it implements the rows itself). The installed build is read because it is the DLL on this machine, and its structure is the same (below). The SHA-256 values are digests of the whole files, given to identify the builds; they are not file content.

**The shipped configuration is `Release`, not `FinalRelease`** [binary: r11687 PDB, object paths `Build\Release\Unity<n>.obj`] [source: the build script's `Release` configuration has `/O2`, a unity build of 20 files with the `Cy*` wrappers excluded and the text manager isolated, and no `/GL`; `/GL` is only on `FinalRelease`]. So the cross-translation-unit inlining the draft flagged does not apply to this build; inlining is possible only within one unity file. The read below does not rely on that: it scanned the whole `.text`.

## The latitude functions

In both builds [binary: both builds, PDB procedure records and code]:

- **The signed-minutes function of the plot class** (`getLatitudeMinutes`) is the only function that computes latitude. It asks the map for its wrap flags and grid size through the map's virtual interface, takes the top and bottom latitude through two out-of-line getters, and interpolates linearly in whole minutes: the plot row times the latitude span times sixty, divided by the grid height (one less than the height when the map does not wrap in Y), plus sixty times the bottom latitude. A map that wraps in Y only (tilted axis) uses the column and the width less one instead. Integer division truncates. r11687: RVA 0x0040DB30, 237 bytes; installed: RVA 0x0040E330, 351 bytes (the fork's row-range branch makes it longer).
- **The two degree wrappers** (`getLatitude`, absolute degrees; `getLatitudeRaw`, signed degrees) each call the minutes function and divide by sixty; neither recomputes anything. r11687: RVAs 0x0040DC20 and 0x0040DC40.
- **None of the three is address-taken**: no stored pointer to any of them exists anywhere in the file (a dword scan over every section) [binary: both builds].
- **The top and bottom latitude getters are identical-code-folded** [binary: both builds]. Each is a single field read, and the linker merged each with every other getter of the same shape, so the address the PDB names for the map's top-latitude getter is also the target of unrelated getters (a selection group's unit count, army and AI code). They may be called, for example to read the band ends; **they must never be detoured**, because a detour there would change dozens of unrelated functions.

## Every latitude site, and its disposition

The scan attributed every instruction in `.text` to its PDB function and listed each direct call, tail jump or stored reference to the three latitude functions. The results are identical in both builds except for addresses [binary: both builds].

| Site (function in the PDB) | Reaches latitude through | Disposition |
|---|---|---|
| Plot: can this plot hold a bonus (`canHaveBonus`), two calls | the absolute-degree wrapper | **Rule**: bonus latitude limits, used at map generation and whenever a bonus is placed or discovered |
| City: can this city build a building (`canConstructInternal`), two calls | the absolute-degree wrapper | **Rule**: building latitude limits |
| Game: the spawn-plot enumerator (`enumSpawnPlots`), one call each | both wrappers (absolute or signed, by the spawn's setting) | **Rule**: spawn latitude ranges |
| Python wrapper: plot latitude (`CyPlot::getLatitude`), a tail jump | the absolute-degree wrapper | **Rule**: every Python reader (map scripts, events, natural wonders, the World Builder) |
| Plot: set the feature type (`setFeatureType`), one call | **the minutes function directly**: the absolute-degree wrapper was inlined here, so it calls the minutes function and divides inline | **Cosmetic**: picks the feature's art variety, which is saved with the plot but drives only the art |
| Text: plot help (`setPlotHelp`), one call of each | the absolute-degree wrapper, and the minutes function directly | **Text only** |
| Text: building requirements (`buildBuildingRequiresString`), two calls | the absolute-degree wrapper | **Text only** |

**No dead sites were found**, and **no inlined copy of the minutes computation exists** outside the minutes function [binary: both builds]. The scan looked for the computation's arithmetic shape (a multiply by sixty followed within a few instructions by a signed division) across the whole `.text`. It matched both branches of the minutes function, the positive control, and three other functions (barbarian city creation, the starting-plot range, the AI's bonus value), which scale unrelated quantities by different factors and read neither the map's latitude fields nor a plot row. A second check listed every function that calls both the top and the bottom getter: only the minutes function, plus one AI function whose calls are to unrelated folded getters on unit-derived objects.

Outside the DLL [source]: one older Python map-script helper of the mod computes its own latitude in Python from the map's top and bottom latitude rather than asking the plot. It runs only at generation inside a map script, so it is the map script's concern, not a DLL site.

## What must be detoured

**One detour covers every site: the signed-minutes function of the plot class.** Every rule-relevant, cosmetic and text site reaches it, directly or through the two wrappers, which call it out of line [binary: both builds]. There are no accepted gaps for the r11687 build.

- The degree wrappers need no detour of their own: they derive degrees from the minutes function's return value, so they follow it.
- A future C2C revision is a new build and needs this read again (FIX-002 item 3): a different configuration (`FinalRelease`, with `/GL`) could inline the minutes function into its callers.
- The minutes function carries its own arithmetic and calls no shared interpolation helper; it calls only the map accessor, the map's virtual queries and the two folded getters [binary: r11687]. So detouring it touches latitude alone, and the helper the source shares with longitude is not involved. The longitude function itself was not read.

## Hashed window

One window, at the minutes function's entry in the r11687 build: 64 bytes, of which 48 are compared (30 distinct values); every base-relocation slot and every relative call displacement is masked. A masked scan of the whole `.text` finds it exactly once, at the function's entry [binary: r11687]. It is generated with civ4-mod-loader's `tools/hash-signature.py` from a raw file that stays on the maintainer's machine, and it is committed as `signatures/dll-c2c-r11687-6af40fb9/latitude-minutes.sighash`. The loader publishes no windows for a game DLL, so the image is listed in `signatures/no-loader-windows.txt` with the loader pin, which `make check-signatures` requires and holds (a stale line fails).


## r11689: the window matches once, no coverage read (2026-12-08)

The adapter no longer gates on a build (FIX-002 item 3), so a build without its own coverage read runs and its log says `coverage=unread`. A host-side scan of the executable sections of the shipped r11689 DLL (a local copy, outside every repository) for the committed `latitude-minutes` window finds **exactly one match**, at an RVA other than the window's published one [binary: r11689 DLL copy, scanned with `civml-sigprobe`, 2026-12-08]. The same window matches the r11687 control once, at its published RVA. The window's row-load displacement is unmasked, so the match also shows that the minutes function reads the row at the same field offset as in r11687. **Not read:** whether r11689 has any other site that reaches latitude (the table above is r11687's, and the r11688 and r11689 changelogs mention save-compatibility changes). That read is due when the window is next touched, and the build then joins `kReadBuilds` in `adapters/c2c/latitude/builds.cpp`. The residual risk of running unread is that a new inlined copy keeps stock latitudes in some rules; it cannot crash.

## How the adapter locates the site

Since 2026-12-22 the adapter does not scan: it takes the function's address and the row member from the user's PDB map and verifies the committed window at that address (FIX-002 item 2). The counts above are reads of the window, not a description of a run-time search.

## Related

- [FIX-002: Latitude delivery](./architecture/adrs/fix/FIX-002-latitude-delivery.md)
- [CEF-003: Adapter layout and identity](./architecture/adrs/cef/CEF-003-adapter-layout-and-identity.md)
- [Stock game DLL latitude read (Spike L4)](./latitude-stock-bts.md)
- [Parent: docs](./INDEX.md)

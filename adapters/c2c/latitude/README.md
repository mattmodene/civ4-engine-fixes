# C2C latitude adapter

**Purpose**: The Caveman2Cosmos adapter of the latitude fix (FIX-002): a map script declares the row band its map uses, and the game DLL's latitude follows it.
**Last Updated**: 2026-12-22
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## What it does

One DLL over `lib/latitude` (the interface is the head comment of `lib/latitude/latitude.h`). It supplies what is per DLL: the one detour and the plot's row member. Validation, the band mapping, the per-map cache, the handler of the loader's map watch (loader ABI 1.3: the loader interposes the exe's three map calls once for every watcher and hands the library their events), the Python reads and the capability `latitude-rows/1` are the library's. The capability is announced at `gamedll-ready` only while the watch is on; otherwise it is withheld with one WARN line (`latitude-rows map-watch=<word> capability=withheld treated=pass-through`) and the module stays loaded with stock latitudes. A watch the loader withdraws later, or an event it could not deliver, turns the lookups back to stock (FIX-002 item 4: `map-watch=<word> after=announce`, `missed-event`). The formula kind is signed minutes.

## Located through the PDB map, no build gate (FIX-002 items 2 and 3; CEF-003)

The adapter has no identity set. It declares no mod scope to the loader, and runs only on the mods its `mods` list names, by the active mod's folder name (`mod_gate`, CEF-003 item 7). It declares the loader's needs bits `CIVML_NEEDS_PDB_MAP` and `CIVML_NEEDS_MOD_ADAPTER` ("an adapter of whatever mod DLL loads"; the sidecar's `needs` words are `pdb-map` and `mod-adapter`). Its one detour site and its one field come from the user's own symbol map of the mod DLL, which civ4ml-manager builds from the PDB the mod ships (HOOK-004 in civ4-mod-loader). The names it asks for are in `c2c-latitude.pdb-requests.txt`:

- `?getLatitudeMinutes@CvPlot@@QBEHXZ`, the plot class's signed-minutes function: a `CIVML_SITE_PDB_SYMBOL` site, whose committed hashed entry window (`signatures/dll-c2c-r11687-6af40fb9/`) is verified at the symbol's address before anything is written.
- `field CvPlot::m_iY`, the plot's row, bound through `field_info` as a signed 16-bit integer. No offset is compiled in.

`make stage-play` stages the list as `tools/pdb-requests/c2c-latitude.txt`, where the manager reads it; it is never installed. Both names come from the mod's published source and the loader's records; on 2026-12-22 the loader's map tool resolved both in the installed C2C PDB, off-game, the field as a signed 16-bit integer; a game run on 2026-12-22 applied the band with them (see Run in game; a wrong name shows as `symbol-not-found`). The mod applies `__thiscall` to this member function, as the replacement does.

**No map, no fix.** A player without the mod's PDB, or whose map the manager has not built, gets the mod's own latitudes and a log line. There is no scan fallback (owner decision, 2026-12-20).

### When the adapter stands down

The plan is checked in `module_init` before anything is registered. On any failure the adapter writes one WARN line, `disabling reason=<reason> detail=<name> notice=fix-not-applied`, asks to be disabled and writes nothing; the game runs with stock latitudes.

| Reason | When |
|---|---|
| `no-pdb-map` | no map is selected for the mod DLL, or the map is of another age |
| `symbol-not-found` | the map lacks the function or the member (`detail` names which) |
| `offset-miss` | the entry window does not verify at the symbol |
| `type-mismatch` | the map says the member is not a signed 16-bit integer |
| `field-info-absent` | the loader offers no `field_info` (the module declares ABI 1.6, so an older loader refuses it before this; the check keeps the function from being called blind) |
| `field-refused`, `site-refused` | the loader refused the query for another reason (`detail` carries the status) |

The other reasons carry no `notice=fix-not-applied`: `mod-not-supported` (another mod is active), `python-bridge-absent`, `no-window` (none in the compiled-in table), `map-watch-refused`, `capability-refused`. A refusal of the detour registration itself is `detour-refused`, with the marker. When no mod DLL ever loads, the loader writes its own `not-loaded reason=no-mod-dll notice=fix-not-applied`.

- **The capability waits for the commit.** `latitude-rows/1` is announced from the `gamedll-ready` phase, after the loader has committed the plan, never from `module_init`, so a refused site never shows it.
- **Coverage is log context.** The adapter logs `attempting PDB-located site, coverage=read|unread`. `read` means the DLL's CodeView GUID and age are a build with its own coverage read (`kReadBuilds` in `builds.cpp`: r11687 as shipped, age 1); `unread` is every other build, including an unreadable identity. It never decides whether the adapter runs. The residual risk of an unread build, a new inlined copy of the latitude computation somewhere, is that some rules keep stock latitudes; it cannot crash the game.

## Run in game

On 2026-12-22, on the Steam copy and the installed C2C build, one session with the map (the band applied, no WARN or ERROR line) and one without it (`no-pdb-map`, stock latitudes). Later that day the owner's play session, on a play profile, loaded an existing save and the band was read on load. The details and what is still unshown (the other stand-down reasons, another build, a second mod, climate parity) are in FIX-002, Verification Obligations.

## Never detoured

The shared minute-interpolation helper (the mod's source uses it for longitude too), the top and bottom latitude getters (identical-code-folded with unrelated getters), and the degree wrappers (they follow the minutes function). See `docs/latitude-coverage-c2c.md`.

## Classification and policy

`gamestate`, `derived` (CEF-002). It declares the loader's session gate and the loader decides per game (FIX-002 item 8; CEF-002 items 3 and 5, owner decision "These should be able to run without multiplayer"):

- **Single player and hotseat:** it runs by default, with no `multiplayer` key. Hotseat counts as single player.
- **Network and play-by-email games:** it keeps the game's own latitudes (it is inert: no row read, `latitude-rows/1` hidden) unless you set `multiplayer=on` in the `c2c-latitude` section. PBEM counts as a network game.
- **Game type unreadable:** if the loader cannot tell which kind of game it is, the adapter stays inert unless `multiplayer=on` is set.
- **With `multiplayer=on`:** every player in the game must run the same adapter, the same configuration and the same map script, or the players' games diverge. The loader logs a warning when the key is set.

The module's `multiplayer=off` setting removes the network consent only; the adapter still runs in single player.

## World Builder files and saves (FIX-002 item 7, D10)

The adapter writes nothing into a save or a World Builder file. A World Builder file loses the rows, so stock latitudes apply to it. A save loaded without the loader, or with the adapter disabled, also loads with stock latitudes. A map built from a scenario is likewise not covered.

## Authorisation (CEF-003 item 7)

See [AUTHORISATION.md](./AUTHORISATION.md): the maintainer's 2026-11-28 extension of the Civilization IV exception to mods' game DLLs (never commercial, never to remove the need to own the game; it lapses for this mod if its team objects).

## Tests

`make test` runs `test-c2c-builds` (the read-build lookup) and `test-c2c-latitude-module` (the module against a fake loader: the request list names what the module asks for, every stand-down registers nothing, the row is read at the offset the map gives); `make test-loader-hosted` runs the adapter through the loader's own module host over a fake mod DLL and a synthetic symbol map (`tests/loader-hosted/test_c2c_latitude.cpp`: a verified plan runs; a missing map, a map of another build or age, a missing function or member, a window that does not verify, a member of another type and another mod each stand it down with nothing written). Neither reads a real PDB; the in-game run is not covered by either.

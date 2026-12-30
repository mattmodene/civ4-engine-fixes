# Headless Map-Generation Launch: Mechanism, Evidence and Gap

**Purpose**: How Civilization IV: Beyond the Sword with the Caveman2Cosmos (C2C) mod is launched unattended under Proton for a map-generation census run: the launch chain and why each part is what it is, the failures seen when it was wrong, the researched negative that the game has no command-line or ini way to start a fresh map, how a map and its census are made with no operator, why `/FXSLOAD` failed and the one form that reaches the game (2026-12-07), the `/ALTROOT` facts, and the open issues.
**Last Updated**: 2026-12-22
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

One map with its census is made with `civ4-test map-census` (see "One map and its census"), inside a profile run. This note keeps the mechanism of the launch and the evidence for it. Paths are placeholders: `<steam-root>` is the Steam installation, `<steam-library>` a Steam library folder (there can be several), `<prefix>` the Proton prefix of app 8800 (`<steam-root>/steamapps/compatdata/8800`), `<game-dir>` the folder holding `Civ4BeyondSword.exe`, and `<mod-dir>` the installed C2C mod folder.

Evidence labels: `[config]` is read from a configuration or manifest file on disk; `[observed]` is what a real run did; `[forum]` is a dated public post; `[source]` is read from published mod source; `[inferred]` is reasoned from the rest and not confirmed; `[gap]` is a fact looked for and not found. `[binary-derived]` is read from static analysis of the game executable (a copy of the DRM-free GOG build, 2026-12-07, under the owner's exception for Civilization IV in the container's reverse-engineering rule); it is never `[documented]`, and it carries no addresses or bytes here. Everything not marked `[binary-derived]` comes from outside the executable, and nothing is `[documented]`.

The harness in this repository (`harness/civ4-test`, `harness/launch_hold.py`) starts the game through civ4ml-manager's `launch` inside its own guard (CEF-007 item 5 step 6); this note is the background to the launch chain the manager's launcher uses, and to why a new map needs either `quickstart` or a person at the menu.

## Facts about the setup

- The game's `CivilizationIV.ini`, its `Logs/` (including `PythonDbg.log`) and its `Saves/` live in the prefix, under `<prefix>/pfx/drive_c/users/steamuser/Documents/My Games/Beyond the Sword/`. [config] The GOG copy's folder is spelled `Beyond The Sword` `[observed]`; the harness finds each part of the path in any letter case and refuses two names that differ only in case (CEF-007 item 13).
- The installed mod is `<game-dir>/Mods/Caveman2Cosmos`; it may be a symlink to a checkout elsewhere (`<mod-dir>`). Its map scripts are in the mod's `PrivateMaps/`. [config]
- That Documents folder holds `PublicMaps` in the observed prefix and no `PrivateMaps`. A tool that writes a file there must create the folder first. [observed 2026-12-03]
- The ini already stores the last new-game settings (`Map`, `WorldSize`, `SeaLevel`, `Climate`, `mainmenumods`) in its `[GAME]` section. [config]

## Command-line options

[forum] CivFanatics thread "Command Line Options" (https://forums.civfanatics.com/threads/command-line-options.172014/, started 2006-05-23; `mod=` reported tested the same day; syntax re-confirmed by posters through 2025-02-01). A Firaxis-attributed list quoted there gives:

| Option | Quoted meaning |
|---|---|
| `mod=foo` | specify the mod |
| `multiple` | allow multiple instances |
| `ini=foo` | specify the ini file |
| `/altroot=foo` | alternate root for save files |
| `/FXSLOAD=foo` | specify a file to load |

The Steam form `-applaunch 8800 -mod="<name>"` appears in a self-written launcher ([forum] CivFanatics thread "Batch file to launch Civ4BtS", https://forums.civfanatics.com/threads/batch-file-to-launch-civ4bts.249803/, 2007-11-09).

## The launch chain: replicate the Steam launch

The chain mirrors what Steam itself does for app 8800. Getting any link wrong has a visible cost (see Failures).

1. **Proton: the compat tool Steam maps to app 8800, not Proton Experimental.** The mapping is in `<steam-root>/config/config.vdf`, under `CompatToolMapping`, key `8800`, field `name`. The tool is found at `<steam-root>/compatibilitytools.d/<name>/proton`, or under a library's `steamapps/common/<name>/proton`. If the mapping cannot be resolved, stop; do not guess, because a wrong Proton damages the prefix. [config] The observed mapping was a GE-Proton build; the build name is per machine and is not pinned here.
2. **Through the Steam Linux Runtime the Proton declares, resolved and never hardcoded.** A modern Proton runs inside a pressure-vessel container, and the Proton names the runtime itself in `<proton_dir>/toolmanifest.vdf`, key `require_tool_appid`. The runtime is found by its `appmanifest_<appid>.acf` across every library listed in `<steam-root>/steamapps/libraryfolders.vdf`; it can be in a library other than the main one. If a runtime itself requires another, follow the chain and wrap outermost first; error on a cycle or an appid no library provides. [config] The command has this shape:

   ```text
   <steam-library>/steamapps/common/<runtime>/_v2-entry-point \
      --verb=waitforexitandrun -- \
      <proton_dir>/proton waitforexitandrun <game-dir>/Civ4BeyondSword.exe "mod= mods\Caveman2Cosmos"
   ```

   with the environment `STEAM_COMPAT_DATA_PATH=<prefix>`, `STEAM_COMPAT_CLIENT_INSTALL_PATH=<steam-root>` and `SteamAppId=8800`.
3. **Mod argument: one argv word, `"mod= mods\Caveman2Cosmos"`.** This is the form C2C's own published launch batch file uses; the space after `=` is the character the argument parser eats. Wine quotes the word because it contains a space. [config] The older form `mod=\Caveman2Cosmos` worked alone but broke when a quoted `/FXSLOAD=` argument followed it: the game read the mod name with a trailing space and reported an invalid mod directory. [observed 2026-11-29; the reading rule is [inferred], not read from the executable]
4. **Container filesystem access.** The pressure-vessel container needs a read-write mount of the directory that holds the mod when the mod folder is a symlink out of the game directory: `PRESSURE_VESSEL_FILESYSTEMS_RW=<directory holding the mod checkout>`. [config] The other launch-option variables Steam sets for the app are copied the same way, each overridable.
5. **Environment reaches the game's Python.** Variables set on the Proton command (for example one naming where a census file is written) reach the game's embedded Python: a census taken on 2026-11-28 held the output path and the forced seed given this way (civ4-map-scripts `docs/validation/2026-11-28-rng-parity.md`). [observed] The manager's `launch` hands none of the harness's variables on (CMM-011 Appendix A.5), so nothing here relies on this route.

## Failures seen when the chain was wrong

- **Proton Experimental with `mod=C2C`** raised a prefix-upgrade error and `"Mods\2C is an invalid mod directory"`, and loaded the game with no mod. [observed 2026-11-28] The Proton Experimental choice was the cause of the prefix damage.
- **A hardcoded sniper runtime (steamrt3, Python 3.9)** crashed the GE-Proton build with `ImportError: cannot import name 'Self' from 'typing'`; Python 3.9's `typing` has no `Self`. The build declared the Steam Linux Runtime 4.0 (steamrt4, Python 3.11). [observed 2026-11-28] The runtime a Proton runs in must be the one it declares, hence step 2.
- **`/FXSLOAD=` was ignored on 2026-11-29.** Tried twice (a quoted prefix path containing spaces, then an unquoted `Z:` path with no spaces); each time the game reached the C2C main menu without loading the save. [observed] The Firaxis-attributed post lists the option and no poster confirmed it. Later attempts (a space-free copy beside the mod, an edited save) failed the same way. **Explained on 2026-12-07 by quoting: see "Why `/FXSLOAD` failed, and the form that reaches the game" below.**

### Prefix repair after a wrong-Proton launch

A launch with the wrong Proton against a prefix another build created can leave the prefix's version marker inconsistent, shown as a prefix-upgrade error on the next launch. The fix is to launch the game once normally through Steam, which rebuilds and updates the app 8800 prefix with its configured Proton, then retry. A launcher should not repair the prefix itself. [observed 2026-11-28]

## Why `/FXSLOAD` failed, and the form that reaches the game (2026-12-07)

The earlier attempts above are kept as observed. Their cause is now explained, and one live launch with the working form loaded the save (see "What the live launch showed" below).

**The game reads the value from between two double quotes.** [binary-derived: static analysis of the GOG exe copy, 2026-12-07] The parser copies the raw command line (`GetCommandLineA`, not the split argv), lowercases it, finds `/fxsload=`, and takes the text between the next two `"` characters after it. If either quote is missing, the path is empty, and an empty path is silently ignored: no log line, no dialog, the game goes to the main menu. The extension must be one of the game's save extensions, matched case-insensitively. The game's own relaunch code (used when it switches mods) writes `/fxsload="<path>"`, which is the form the parser expects. Every earlier attempt passed one argv word `/FXSLOAD=<path>` with no quote of its own `[config]` (read from the harness source), so the parsed path was empty, whether or not the path had a space `[inferred]` (no run logged the command line the game saw).

**What Wine does to the word.** [observed: no-game probe, 2026-12-07] A small self-built 32-bit program printed its raw command line when started through the same Proton and runtime chain as the game, with the mod word first and the `/FXSLOAD` word last. Wine wraps an argv word that contains a space in double quotes and escapes an inner `"` as `\"`; a word with no space is not wrapped (its inner quote is still escaped). With a path that contained a space:

| Argv word | Command line the program saw | Value the parser extracts |
|---|---|---|
| a. `/FXSLOAD="<path>"` | `"/FXSLOAD=\"<path>\""` | the path plus a trailing `\`: wrong |
| b. `/FXSLOAD="<path>` (opening quote only, last word) | `"/FXSLOAD=\"<path>"` | the exact path: right |
| c. `/FXSLOAD="<path>` with a path that has no space | `/FXSLOAD=\"<path>` (no wrapper) | empty: ignored |

**The working form and its two constraints.** Form b: one argv word, `/FXSLOAD="<Windows path>`, opening quote only. Wine's own closing quote ends the value. The constraints follow from the table:

1. **The path must contain a space** (the game-visible Windows path: a folder under `My Documents` already has one). With no space nothing wraps the word and the value is empty. There is no workaround for a space-free path in this form; the harness refuses it.
2. **The word must be the last argument**, and the path must not end in `\`. A later word with its own quote would end the value early, and a trailing backslash would escape the closing quote.

The harness does not build this word. It hands the manager a verified copy of the save with `launch --load-save COPY` (CMM-011 Alternative 18), and the manager's launcher puts the word on the launcher's command; the harness makes the copy inside a `civml saves` subfolder of the configured folder, so the path has the space the parser needs whatever the configured folder is called, and refuses a copy path with no space or a trailing backslash before it makes the copy (`launch_hold.plan_load`, `saves.fxsload_path_problem`). An alternative that does not depend on Wine's quoting is a small launcher inside the prefix that calls `CreateProcess` with the literal command line, as the game's own relaunch does; the probe made it unnecessary, and it was not built.

**What the live launch showed (2026-12-07).** `[log]` **LOADED.** A single live launch on the Steam build with the mod loader installed, passing form b as the last argument (the path contained a space and was a game-visible Windows path), made the game load the named save with no operator action. Evidence: the in-game console answered from the loaded game with the save's grid, turn and map script, and a whole-map dump of it was byte-identical to a dump of the game the operator had loaded through the menu earlier in the session (that this was the same save is `[inferred]` from the turn and the map; only the `/FXSLOAD` path named the copy that was loaded). The earlier failures are therefore consistent with the empty path, not a dead switch `[inferred]`.

**A second live launch (2026-12-08).** `[observed]` `launch-hold --load-save` on the Steam build with the loader and the shipped modules installed: the game loaded the named save by itself, and `civ4-test spike await-load` returned `loaded` with an equal map dump. So the form has now loaded in two live launches, not one.

**What is still `[gap]`.** A launch without the mod loader installed, and the GOG build, are untested. No operator observation was recorded of whether a menu was shown before the load. Whether a second consumer of the same value (the game reads the save header to set up multiplayer, hotseat or PBEM modes) needs flags was not traced into the mod DLL; the single-player load worked without any. The Steam launch with the loader installed is shown to load, and the two untested cases stay named here.

### Loading a save at launch: `civ4-test launch-hold --load-save`

A launch is always a step of a profile run (CEF-007): the run's test profile is applied first, and with the empty profile (`none`, or a test profile without `--loader`) the game runs with no loader at all. To load a save at launch, launch through the hold helper:

```
civ4-test launch-hold --run-dir DIR --load-save SAVE --save-copy-dir DIR2 [--dry-run] [--no-mod] [--ini-set SECTION.KEY=VALUE]
```

- **The word is the last argv word.** The helper calls civ4ml-manager's `launch --profile test-<runid> ... --load-save COPY`, and the manager's launcher appends the `/FXSLOAD` word last. `--dry-run` prints what the helper would do and the copy it would make, and starts nothing. On Steam the game's process shows the word as `/FXSLOAD="Z:\...\<name>.CivBeyondSwordSave`, with an opening quote and no closing one, and the saves guard matches it to the launch [observed, 2026-12-22]. A load at launch is `[gap]` on Heroic until a first run there (CEF-007, Negative consequences).
- **The save is copied, never moved or written.** `SAVE` stays where it is. A verified copy goes into the `civml saves` subfolder of `DIR` (`--save-copy-dir`, `CIV4_SAVE_COPY_DIR` or `[paths] save_copy_dir`; the harness creates the subfolder, whose name supplies the space of constraint 1, so `DIR` needs none): `DIR` must be a folder the Steam Linux Runtime shares with the game (so the game sees it as a `Z:` path), and lie outside the game folder, its `Saves` folder, the installed mod, any clone and any git work tree (a relative path is made absolute first). The copy is written exclusively and hash-checked, an existing copy is reused only when its sha256 matches, a different file of that name is never overwritten, and after the game exits the copy is checked unchanged (exit 4 if the game changed it). The copy is left in place.
- **A reload inside a running game is not a relaunch.** It uses the console's `CyInterface().exitingToMainMenu(<absolute path>, False)` (AUT-002); `/FXSLOAD` stays the route at launch and, with a quit and a relaunch, from the main menu.
- **Gated like every launch of this helper.** The run must still hold its lock (the harness asks for and records no approval; CEF-005 item 13), the game must be down, and `status --json` must show the run's test profile applied with its digest and no drift (CEF-007 item 5 step 6); any STOP ends the run before a copy is made, an ini is edited or a game is started. The ini guard restores `CivilizationIV.ini` when the game has gone, as for every launch of this helper. `--dry-run` also runs the copy's refusal checks read only (an existing copy with other bytes, a leftover `.civml-part`) and says whether the copy would be reused or new; `--restore-ini --yes --dry-run` restores nothing.
- **`--profile-listing`** prints the profile folder's listing (sha256 of `CivilizationIV.ini` and every file under `Saves/` and `Logs/`, size and mtime of the rest) read only. A documents folder that is not there, or cannot be listed, is an error, never an empty listing. There is no `--altroot` option: a live run showed that the exe's `/altroot=` moves the whole profile (see "`/ALTROOT`" below), so the harness neither builds nor accepts the word.
- **A failed ini restore is loud.** If the ini cannot be written back at the end (for example because the profile folder was moved or removed while the game ran), the helper prints a warning naming the backup and whether its folder is gone, logs a STOP, exits 5 and moves or recovers nothing; the owner puts the ini back by hand.
- **A launch without the loader** is a launch under a profile that installs none, and is untested with a save to load.

### Pack files, `civ4ml.ini` and a newer loader

The harness checks no installed file. Map-script packs are profile content (`--pack ID` of a test profile): civ4ml-manager places them under `civ4ml/packs/<id>/` with the rest of the install and holds them under its one ledger (CMM-011 in civ4ml-manager). The harness reads the applied state only through the manager's `status --json` (the run's profile applied, with its digest and an empty `drift`) before it launches.

**`civ4ml.ini` is the user's file, and the manager writes it** (owner, 2026-12-08: "Change the harness so civ4ml.ini counts as your file"; and 2026-12-13, generated whole from the profile, CEF-005 item 34). The harness never writes it: to change what a run loads, it writes a different test profile and applies it. The overlay inis of the latitude session (`module_ini_mp2`, `module_ini_mp10`) are translated into loader options and module keys of the run's profile. The `--restore-ini` of `launch_hold.py` is another thing: it recovers the game's `CivilizationIV.ini`, not `civ4ml.ini`.

**A newer loader** reaches a game folder as every newer byte does (CEF-005 item 35): the producer refreshes its canonical stage in place, and applying the same profile again replaces every installed file whose stage bytes differ (`civ4-test profile apply --restage` rebuilds this repository's stages first). The ABI gate is the manager's (`module-abi`).

The `mod=` parser has the same raw-command-line style. [binary-derived] It skips five characters after `mod=` and reads to the next `"` or the end of the line. That explains why `mod= mods\<name>` needs its space, and the 2026-11-29 trailing-space bug: with the unquoted mod word, the read ran on to the opening quote of the `/FXSLOAD` word.

## `/ALTROOT`: an alternate root for saves and user data

The post above lists `/altroot=foo`. What the executable does with it [binary-derived: static analysis of the GOG exe copy, 2026-12-07; partial]:

- It is read from the split argv (not the raw line, unlike `/fxsload`), so Wine's quoting of a path with a space should be handled correctly `[inferred]` (standard argv splitting; not observed). The word matches case-insensitively, the value is the rest of the word, and the last occurrence wins.
- The value is normalised (`/` to `\`, a trailing `\` added). **The directory must exist before launch**: the root is registered only if it does.
- It redirects, relative to the root: every `Saves\` subfolder (single, its `auto` and `quick` folders, multi, hotseat, pbem, pitboss, WorldBuilder), `CustomAssets`, `PublicMaps`, `MODS`, `Replays`, `ScreenShots`, `TransferredMaps`, `Patch`, and the `cache` and `Profiles` folders. So the quick-save slot moves with it `[inferred]` from the folder table, not run.
- **[observed] Live spike S7, 2026-12-08: `/altroot=` MOVES the owner's whole profile into the root; it does not isolate it.** On a Steam-build launch with `/altroot=<folder>\` the `CivilizationIV.ini`, `Saves\`, `Logs\`, and the `AppData/Local` cache and `Profiles` were found in the alternate root afterwards and gone from the original `My Games` folder (the launch-hold ini restore then failed with `[Errno 2]`, because the ini had been moved away). The earlier `[gap]` about the ini and logs is closed by this run: both move. The owner's profile was put back by hand. The harness therefore has no `--altroot` option.

## Startup ini keys that may matter (leads, not findings)

- `[DEBUG] Autorun` is the ini key behind the engine's `GetAutorun()` flag (with `[DEBUG] AutorunTurnLimit`, "number of turns to autorun before exiting, 0 for no limit"). [binary-derived] No command-line key or registry value sets it; the only readers are the two ini reads.
- **`[CONFIG] quickstart`** ("single-player games only") and `[GAME] PlayLastWorld` ("set to 1 for the map from the previous game") exist as ini keys, and the first is consumed during start-up before the second is read. [binary-derived] **Correction (2026-12-14): the key is `quickstart` under `[CONFIG]`, not `[DEBUG] QuickStart`.** The game itself writes it there (`[CONFIG] quickstart = 0`, with `[GAME] QuickHandicap`, `gametype`, `Map`, `WorldSize`, `SeaLevel`, `Climate`, `GameSpeed`, `Era` and `[CONFIG] maprandseed = 0`), read from the owner's `CivilizationIV.ini` [config]. It looks like an existing unattended single-player new-game path, and `civ4-test new-game` uses it as a black box for one launch (see "The manual step"). What it does, and whether C2C honours it, is `[gap]` until the first live trial; `maprandseed`'s effect is `[inferred]`.

## The gap: no documented way to start a fresh map from outside

**No documented command-line argument makes Civ4 generate a fresh map and start a new game without a person starting one.** (The undocumented `[CONFIG] quickstart` ini key above is the lead the harness now tries; see "The manual step".) C2C has no Play Now button; a new game is started through Custom Game. [gap] This was researched, not assumed:

- No `quickstart`, `autostart`, `autoplay` or `autorun` launch flag exists for Civ4. A web search on 2026-11-28 found those tokens only for 0 A.D., a different engine. The two CivFanatics command-line threads above list `mod=`, `multiple`, `ini=`, `/altroot=` and `/FXSLOAD=` and no auto-start flag. [forum] [gap]
- The map script's "profile" (C2C's "Earth Generator" dropdown in the `C2C_FlexibleSpace` map script) is a map-script custom option chosen on the setup screen. It is not an ini key or an environment variable, and there is no documented way to preselect it from outside the game. [source] The run-scoped wrapper map script answers the option's default instead (`--map-option 0=N`).
- The engine calls mod Python at `preGameStart()` and fires the `GameStart` event after generation begins ([source], C2C `CvAppInterface.py` and `CvEventManager.py`), but no documented Python entry point starts a new game from the main menu; `CyGame` works on a game that has already started. A mod-side autostart would be unproven engine work. [gap]

## The manual step

Fresh generation by this launcher alone needs **one manual click**: the launcher preseeds the ini, launches to the C2C main menu, and a person starts a new game with Custom Game (picks the generator, then Launch). Everything before that click (ini backup and settings, launch) and after it (waiting for output, collecting it, shutdown, ini restore) can be automated. This remains the stated manual fallback (`spike make-save --start operator`).

**The unattended route, built 2026-12-14 and observed working on Steam under Caveman2Cosmos the same day (`context: game` 20 to 30 s after the launch, every requested setting honoured; AUT-003):** `civ4-test new-game --run-dir DIR` sets `[CONFIG] quickstart=1`, `[GAME] gametype=singlePlayer`, `Map` and the requested `WorldSize`, `SeaLevel`, `Climate`, `GameSpeed`, `Era` and `QuickHandicap` for one launch under the ini guard (every key must already exist in the game-written ini; the ini is restored afterwards), with a run-scoped wrapper map script (`CefNewGame`) in `PrivateMaps` that pins the grid size and the map script's custom-option defaults. (The runs of that day used the size probe and scripts named directly; the wrapper first ran in the real game on 2026-12-22 and did not load, see "The wrapper in the game's Python".) It detects the game from a new console session reporting `context: game`, records what the game honoured, and quits through the automation module. If the menu persists or no session appears the result is `quickstart-not-honoured` (exit 16) and there is no automatic fallback. The exe's Custom Game path is not reverse-engineered (CEF-005 item 20 and Alternative 5).

## One map and its census

`civ4-test map-census` (`harness/map_census.py`) is `new-game` with a census: the same launch, `Saves` guard, ini guard, own-game rule, start detection and end. Built 2026-12-22. Its first run in the real game, the same day on Steam, gave no census: the wrapper map script did not load. The launch, the end through the module and every guard worked. With the corrected wrapper both commands passed the same day, on Steam under Caveman2Cosmos: `run` brought back the census of an 84x128 map with the forced seed 12345, and `seed-check --rng` found all 64 draws and the closing state equal to the host harness's. The wrapper got its target by name. The saves and the ini were as before, the wrapper was removed and no census was left in `Logs`. `[observed]` Not run in the real game (`[gap]`): the map layer (`seed-check --map`), Heroic, and the wrapper's fallback path on `Z:`, which was not needed.

```bash
harness/civ4-test map-census run --run-dir DIR --world-size WORLDSIZE_HUGE --map-option 0=N [--seed N]
harness/civ4-test map-census seed-check --run-dir DIR --seed 12345 --rng
harness/civ4-test map-census seed-check --run-dir DIR --seed 12345 --map --generators-dir DIR --sea-level SEALEVEL_LOW --climate CLIMATE_TROPICAL [--exact]
```

The run's test profile must hold the Flexible Space pack, the loader and the automation module, and AgentRepl's write mode must be on, as for `new-game`. `--dry-run` prints the plan and changes nothing. The civ4-map-scripts checkout is `--map-scripts-repo`, `CIV4_MAP_SCRIPTS_REPO` or `[paths] map_scripts_repo`.

**How the census reaches the game.** Flexible Space calls a census module, `cmlpack_flexible_space.strip.census`, when the environment asks for one. The pack stage never holds that module, and the launch hands no variable on. The wrapper map script `CefNewGame.py`, which the run places under its ledger and removes, carries both. At its import, before any function of the map script runs, it sets `C2C_CENSUS_OUT`, `C2C_CENSUS_RNG_SEED` and `C2C_CENSUS_RNG_PROBE` (or unsets them) in the game's own process, and puts an import hook in front of the game's own that answers with the module when the map script imports that name. The map script reads the variables at each hook, so they are always there in time. No other file is placed. A map script that is not built on the package is refused before the launch.

**The wrapper in the game's Python.** Three things about the game's importer decide how the wrapper is written. The old and the corrected wrapper were run outside the game with its own `python24.dll` and import hook, read as plain text from the GOG exe: the old one failed as in the real run, the corrected one loaded `[observed off-game, 2026-12-22]`.

- A map script's `__file__` is `assets/<name>.py`, relative to the game folder, wherever the script is `[observed: PythonDbg.log, Steam]`. Nothing can be found from it. The wrapper therefore holds an `import` statement for its target and gets it the way the game itself gets a map script. If the name is unknown there, it reads the file at the absolute path the harness wrote into the copy (`Z:`, links resolved).
- In a module with a dotted `__name__`, Python 2.4 looks for each import in that package first, and while the package is not loaded it looks nowhere else: `import os` fails with `No module named os` `[observed: PythonDbg.log, Steam, 2026-12-22; python24.dll run by itself]`. The census module is therefore made under a name with no dot. The pack's own import still gets it under the full name.
- The game's import hook takes every name, and takes the last entry off `sys.meta_path` while it retries a name it has no script for `[binary: exe-gog-4a0c27e6, 2026-12-22]`. The wrapper's own hook for the census is therefore the first entry. The hook of the Steam exe was not read; its log lines are the same.

At its import the wrapper logs one line that says how it got the target, with its `__name__`, its `__file__` and the working directory.

**A map script that does not load does not stop the game**, which makes a map of its own and reports itself loaded. `new-game` and `map-census` therefore read `PythonErr.log` and `PythonDbg.log` for `Failed to load python module <script>.` and the wrapper's `[CefNewGame] ERROR` lines, in what this session wrote only, and end with `map-script-failed` (exit 1) and those lines. With `LoggingEnabled = 0` in the ini there is nothing to read.

**What comes back.** The game writes the census into its own `Logs` folder, inside the prefix. The harness moves it into the run folder as `census-<stamp>.json`, and `new-game-<stamp>.json` names it. It holds the point of the generation it was taken at (`stage`): Flexible Space writes the file twice in a generation, at `afterGeneration`, before the start positions are placed, and again over it at `normalizeAddExtras`, the last hook. The harness brought back the second one in both runs of 2026-12-22 `[observed: PythonDbg.log, the censuses]`; the seven censuses kept from earlier C2C games all say `afterGeneration` `[observed]`. The censuses of 2026-12-22 still hold no start positions (`cannot read starting plots`: C2C's plots have no `isNone` in Python); civ4-map-scripts' correction has not run in the game. A forced seed the game did not take, or a census that broke off, is exit 1. A file the game was still writing when it ended is moved as `partial-census-<stamp>.json`.

**The seed check** makes one launch for each layer. `--rng` has the game draw a fixed pattern from the reseeded map generator and gives it to `tools/harness --verify-rng`; that map is a throwaway. `--map` generates with the forced seed, runs the host harness with the profile, world size and options the census reports, and compares the two with `--compare`. The first failure ends the command. When the game's census was taken before the start positions were placed, copies of the two are compared without them, and the output and `new-game-<stamp>.json` say "start positions not compared". A later census that has none is compared as it is, which differs there; the output and the result file give the census's own reason. Two things are checked before the first launch when `--map` will run. The real generators are Python 2 code, so `--generators-dir` must name copies that run on Python 3 (the default, the mod's own `PrivateMaps`, holds the originals); a trial of the host harness with the chosen generator shows it (exit 5). And the host harness always generates with the sea level and the climate at index 1 of the mod's lists, which in Caveman2Cosmos are `SEALEVEL_LOW` and `CLIMATE_TROPICAL`; any other value, from an option or already in the ini, is refused (exit 2) with the option to give. What a difference means is in civ4-map-scripts `docs/harness-parity.md`, "Limits".

Exit codes: those of `new-game` (0, 1, 2, 3, 4, 5, 12, 16, 130), 6 no census in time, 8 the game ended before its census; for `seed-check` also 1 a layer that differs and 5 a host harness that could not run. A `Saves` folder or an ini that was not put back is 5, whatever became of the census.

## Open issues

- **`/FXSLOAD=` auto-load did not load a save** on the observed setup, with the value unquoted. The cause is explained (the section above); the quoted form that reaches the game loaded the save in one live launch on the Steam build with the mod loader installed (2026-12-07, `[log]`; see "What the live launch showed"), and `civ4-test launch-hold --load-save` now makes that launch with an installed session. A launch without the loader and the GOG build are untested (`[gap]`). A run using it needs no click, and censuses the same map every time (useful for regression checks, not for generation).
- **`map-census` on the parts that have not run** (`[gap]`): the map layer (`seed-check --map`), a run through Heroic, and whether the wrapper's fallback path on `Z:` can be opened inside the game's container.
- **The census of a loaded save** has no command. The census is taken by hooks of a generation.

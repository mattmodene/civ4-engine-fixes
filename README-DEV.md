# civ4-engine-fixes: developer package (agent automation)

**Purpose**: What the optional developer package is, that it is not for ordinary play, what it needs, how to install and verify it, and where its security notes are.
**Last Updated**: 2026-12-13
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Not for ordinary play

**If you play Civilization IV and did not go looking for this, you do not need it, and you should not install it.** It is a tool for people who script the game: it lets a program on your own machine drive the game's debug console while the game is at the main menu. The fixes themselves (the minimap fix and the others) are a different download and never contain it.

The package holds one module, `automation`, with its metadata file and its default configuration. It holds no fix, no loader and no tool.

## What it needs

- **A loader that offers module SDK ABI 1.3.** The module calls three loader functions (`tick_register`, `python_call` and `map_watch`). The sidecar says `abi_required=1.3`. On a loader that does not offer it the module does not start, and civ4ml-manager refuses to install it (`module-abi`).
- **A single-player game.** The module refuses every command in network and PBEM sessions.
- **For the console: a mod built on BUG** (Caveman2Cosmos is one), with a current AgentRepl installed (AgentRepl is a separate tool of civ4-debug-tools and is not part of this package; the agent test harness's `civ4-test repl install` runs its installer for you, and civ4ml-manager installs none of it; a copy that predates the menu pump, with no `onMenuTick`, leaves the pump with no console to reach). Stock Beyond the Sword has no console here.
- Nothing else: no network access, no listening port.

## The order of control

Nothing is on until you turn it on, one level at a time:

1. **Present only when you list it.** The package is installed by civ4ml-manager only when a developer profile (your play profile plus the module) or a test profile you applied lists it; your everyday play profile never does, and the fixes bundle never holds it. There is no installed-but-off state: a listed module is installed and enabled, an unlisted one is absent. Its default configuration is the module's section with `enabled=true` and no other key (the module has no options), and civ4ml-manager writes `civ4ml.ini` whole from the applied profile. Applying a profile that does not list it removes it: uninstall by unlisting.
2. **Enabled means every feature runs, and nothing more.** Enabling does not switch the console on. The module has no options and no per-feature switches: it is either loaded and enabled, and then every feature it is built with runs, or it is not loaded at all. Today the features are the menu pump, the capture of the game's utility interface, and the commands `menu`, `quit`, `load-quick`, `fill-light`, `fill-rebuild`, `dismiss-popups` and `reveal-map` (`fill-light` and `fill-rebuild` call the game's direct terrain fill once, the routines behind the debug menu's Rebuild Terrain Light and the console's ReBuildTerrain; `reveal-map` calls the console's own Python to reveal the map for the active team and then asks the game to redraw the minimap (the reveal alone sets only the interface bit), and `dismiss-popups` clears the queued popups (the engine's own `clearQueuedPopups()` call), hides the open start and advisor screens (the game's published Python) and reports what it left; it never answers a popup, so a choice popup stays up and is counted in `left`), which act only on a command the console hands over while its own `ENABLE` and `ENABLE_WRITE` both exist, and only in single player. `fog` is later work and is not in the binary.
3. **The console switched on by you.** AgentRepl answers only while its own `ENABLE` file exists, and write commands only while `ENABLE_WRITE` exists. You create them by hand; neither this package nor civ4ml-manager ever does, and the module never creates, writes, removes or imitates either file. Commands run only while `ENABLE_WRITE` exists (the console checks it on every poll), and removing the file stops them at the next check.

## Install and remove

Install it with civ4ml-manager: unpack the archive, list `automation` in a developer profile with this archive's `stage/` folder among the profile's stages, and apply the profile. The manager installs the files from that folder as they are. The plan shows the developer-module warning, and your confirmation of the plan when you apply the profile is your consent (CMM-011 in civ4ml-manager). Do not copy files by hand into the game folder. The archive holds `stage/stage.ini` and `stage/MANIFEST.sha256`, which describe the package for the installer; they are not installed into the game. The configuration file in the archive is the default-configuration input the installer reads; it is not installed as a file.

To remove it, apply a profile that does not list it. Delete `ENABLE_WRITE` when you are not driving the game.

## Verify the download

The release publishes a SHA-256 for this archive next to it (`civ4-engine-fixes-<version>-dev-automation.zip.sha256`). Check it before you unpack:

```
sha256sum -c civ4-engine-fixes-<version>-dev-automation.zip.sha256
```

Inside the archive, `stage/MANIFEST.sha256` lists every staged file with its SHA-256, and civ4ml-manager checks it again at install.

## Security

Read the "Developer package" section of [SECURITY.md](https://github.com/mattmodene/civ4-engine-fixes/blob/v0.1.0/SECURITY.md) before you enable this. In short: any program that runs as you and can write your Civ4 profile folder can run Python inside the game while `ENABLE_WRITE` exists. Keep `ENABLE_WRITE` absent except while you are driving the game, never enable the module on a shared account, and uninstall it when done. Report a vulnerability privately, as SECURITY.md says.

## Licence

MIT, as the rest of this repository: see `LICENSE` in this archive. This project is not affiliated with Firaxis, 2K or any mod team, and contains no game or mod code.

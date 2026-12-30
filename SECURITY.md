# Security Policy

**Purpose**: What civ4-engine-fixes injects into the game, what a user trusts when installing it, and how to report a vulnerability.
**Last Updated**: 2026-12-13
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Supported versions

Fixes land on the latest 0.x release. While the project is below 1.0.0, a fix may change the module ABI, the configuration format or the file layout; the change is listed in [CHANGELOG.md](./CHANGELOG.md).

## What this project injects into the game

- **Native modules.** Each fix is a DLL that the loader loads into the game process. It runs with the game's privileges and patches the game executable's memory (and, for an adapter, a mod's game DLL) at run time through the loader.
- **Nothing on disk is modified.** The game executable and the mod's DLL files are never rewritten; a patch lives in memory for one run and is undone on unload.
- **Configuration**: a module reads its own section of the loader's configuration file.

## What you trust

- **You trust the modules you install.** A module is native code in the game process; there is no sandbox. Install only the modules and adapters you want, from sources you trust.
- **A module checks before it writes.** A patch is applied only after the bytes it is about to change match what the module was written for (a hashed signature check). A game or mod build the module does not recognise leaves the module disabled and logged.
- **The vendored SDK is verified.** The build refuses a vendored SDK whose hash differs from the recorded one.
- **No network connections.** The fixes read the loader's configuration. They do not read or write save files.

## Legal footing may lapse

This project works on the game and on mods' game DLLs on the footing that the rights holders of the game, and of each mod, have not objected. That is a dependency, not a licence: if a rights holder objects, the affected support is withdrawn (for a mod, that mod's adapters only) and this document is updated. No game or mod bytes are published; signatures are committed only in hashed form.

## Developer package (agent automation)

The agent-automation module (`modules/automation/`, CEF-005) is a different thing from the fixes. It is released only as its own optional archive, `civ4-engine-fixes-<version>-dev-automation.zip`, never inside the fixes bundle, and it is **not for ordinary play**: if you did not seek it out, do not install it. Its [README-DEV.md](./README-DEV.md) says what it is, what it needs (a loader that offers module SDK ABI 1.3, a single-player game, a BUG-based mod for the console) and how to verify the download. This section is its threat model.

### What it is and how it is held off

- **An unlisted module is absent, and a switched-off module does nothing.** civ4ml-manager installs the module only from a profile that lists it (a developer profile or a test profile; the owner's play profile never does), and applying a profile that does not list it removes its files. The loader does not load a module configured `enabled=false` at all: its DLL is not mapped and its `DllMain` never runs. An enabled module's `DllMain` is the do-nothing entry point shared by every module here, and its descriptor is a constant with no thread, file access, hook or side effect.
- **The loader's `enabled` key is the module's only switch.** The module has no options and no per-feature switches: loaded and enabled, every feature it is built with runs; otherwise nothing does. The default configuration sets `enabled=true` and nothing else (a profile that lists the module is the decision to have it), and the package check fails any other default or a sidecar that declares an option. Consent is given where a profile that lists the module is applied: the plan shows the developer-module warning, the profile's confirmation covers it (a test profile is never confirmed: the plan digest is the consent), and civ4ml-manager shows a persistent "developer module active" state while it is installed (CEF-005 item 32; CMM-011 item 11 in civ4ml-manager).
- **Commands are gated on AgentRepl.** The module acts only through AgentRepl's console, and only while AgentRepl's `ENABLE_WRITE` file exists. The module never creates, writes, removes or imitates `ENABLE` or `ENABLE_WRITE`; neither does civ4ml-manager. Only the person at the machine creates them, and removing `ENABLE_WRITE` stops commands at the next check.
- **It refuses multiplayer.** It declares the loader's session gate and refuses every command in network, PBEM and hotseat sessions; its console pump runs in single player and hotseat.
- **It cannot end the game by any path of its own.** A source gate (`check-automation-no-exit`) fails any name that ends a process, and its `quit` command goes only through the game's own Exit-to-Desktop call, so the loader still delivers its shutdown phase.
- **No network, no listening port, no IPC** beyond AgentRepl's files in the user's profile.
- **Today** the menu pump and the commands `menu`, `quit`, `load-quick`, `fill-light`, `fill-rebuild`, `dismiss-popups` and `reveal-map` are built (`fill-light` and `fill-rebuild` call one of the game executable's two direct terrain-fill routines once, after checking that a map's terrain and minimap texture exist; the routine is located by its hashed window, on Steam by a scan of the executable's code through the loader, and a routine that is not found exactly once is refused); the pump runs whenever the module is enabled, and the commands act only on a console request in single player while `ENABLE_WRITE` exists. `fog` is later work and is not in the binary.

### In scope

- Any process running as the user that can write the user's Civ4 profile folder can run Python in the game while `ENABLE_WRITE` exists. This is true of AgentRepl already; the module extends it to the main menu, to quick-loading and to quitting.
- A mod or a save that tries to make the module act: the module takes no path and makes no launch request, so nothing in a file inside the `Saves` folder, a save's contents or a mod folder can start one (CEF-005 item 31).
- Any way for the module to act while switched off, while `ENABLE_WRITE` is absent, or in a multiplayer session.
- A package that holds more than the module (a loader file, a second DLL, a fix) or whose default configuration turns something on.

### Out of scope

- A local attacker who already runs code as the user: such an attacker can write `ENABLE_WRITE` and everything else themselves.
- Vulnerabilities in AgentRepl itself, in the game, in a mod or in the loader.

### Guidance

- Keep `ENABLE_WRITE` absent except while you are driving the game.
- Never enable the module on a shared account.
- Remove the package when you are done with it: apply a profile that does not list it.
- Verify the archive against its published SHA-256 before you unpack it.

Reports about this module go through the private channels below, like any other.

## Reporting a vulnerability

Please report privately:

1. Use GitHub's private vulnerability reporting: open <https://github.com/mattmodene/civ4-engine-fixes/security/advisories/new> (Security tab, "Report a vulnerability").
2. Or email security@modene.software with "civ4-engine-fixes security" in the subject.

Do not put details, proofs of concept or file contents in a public issue or Discussion. If you cannot use either channel, open an issue that says only that you have a security report.

Include the version, what you ran, and a minimal reproducing input where one exists. Expect an acknowledgement within a week; this is a single-maintainer project, so fix times vary.

## What is in scope

- A module that applies a patch without the signature check, or that writes outside the memory it names.
- A fix that turns a recognised, safe configuration into a crash (a regression in the game's own behaviour).
- A defect in the vendored-SDK hash check.
- A parser defect in anything that reads configuration.

## Out of scope

- Vulnerabilities in the game, in a mod, in the loader, in Wine, Proton, DXVK or Steam (report loader issues to `civ4-mod-loader`).
- A malicious module the user chose to install.
- Findings that need an attacker who can already write to the game folder.

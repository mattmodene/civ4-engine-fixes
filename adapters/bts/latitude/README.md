# Stock BTS latitude adapter

**Purpose**: The stock Beyond the Sword adapter of the latitude fix (FIX-002): a map script declares the row band its map uses, and the game DLL's latitude follows it.
**Last Updated**: 2026-12-15
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## What it does

One DLL over `lib/latitude` (the interface is the head comment of `lib/latitude/latitude.h`). It supplies what is per DLL: the identity set, the one detour and the plot's row. Validation, the band mapping, the handler of the loader's map watch (loader ABI 1.3), the Python reads and the capability `latitude-rows/1` are the library's. The capability is announced at `gamedll-ready`, only while the watch is on; otherwise it is withheld with one WARN line and the module stays loaded with stock latitudes. The formula kind is percent degrees (`docs/latitude-stock-bts.md`).

## Identity set (CEF-003 item 2)

`builds_table.inc`: the GOG and the Steam stock DLLs, each by CodeView GUID and age 1, with the label of its hashed window directory (`signatures/dll-<label>/`) and the byte offset of the plot's row. An entry with no offset does not compile, so a build without one is unsupported. The two sets (this and C2C's) share no GUID; a test proves it.

The row offset (6, a signed 16-bit field) is `[binary: stock BTS DLL, the verified function's own load of the row, read locally on a copy, 2026-12-02]`, cross-checked against `[source: published Firaxis SDK class layout, read only, 2026-12-02]`. Nothing but the number is recorded.

## Detour

A window site in the mod DLL (rank 6, HOOK-003): the plot class's latitude function, thiscall, 125 bytes, found by its hashed 64-byte window. The top and bottom latitude getters are never detoured; the band ends are read through Python at the trigger.

## Classification and policy

`gamestate`, `derived` (CEF-002). It declares the loader's session gate and the loader decides per game (FIX-002 item 8; CEF-002 items 3 and 5, owner decision "These should be able to run without multiplayer"):

- **Single player and hotseat:** it runs by default, with no `multiplayer` key. Hotseat counts as single player.
- **Network and play-by-email games:** it keeps the game's own latitudes (it is inert: no row read, `latitude-rows/1` hidden) unless you set `multiplayer=on` in the `bts-latitude` section. PBEM counts as a network game.
- **Game type unreadable:** if the loader cannot tell which kind of game it is, the adapter stays inert unless `multiplayer=on` is set.
- **With `multiplayer=on`:** every player in the game must run the same adapter, the same configuration and the same map script, or the players' games diverge. The loader logs a warning when the key is set.

The module's `multiplayer=off` setting removes the network consent only; the adapter still runs in single player.

## World Builder files and saves (FIX-002 item 7, D10)

The adapter writes nothing into a save or a World Builder file. A World Builder file loses the rows, so stock latitudes apply to it. A save loaded without the loader, or with the adapter disabled, also loads with stock latitudes. A map built from a scenario is likewise not covered.

## Authorisation (CEF-003 item 7)

See [AUTHORISATION.md](./AUTHORISATION.md): the maintainer's Civilization IV exception of 2026-11-28 (never commercial, never to remove the need to own the game; it lapses if the rights holder objects).

## Tests

`make test` runs `test-bts-builds` and `test-bts-latitude-module`. `make test-loader-hosted-bts-latitude` runs it through the loader's module host over a fake DLL, with the adapter's mod-DLL window detour; it is part of `make test-loader-hosted`, which `make check` runs.

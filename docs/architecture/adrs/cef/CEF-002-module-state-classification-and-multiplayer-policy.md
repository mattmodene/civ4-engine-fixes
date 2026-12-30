# CEF-002: Gamestate and State Classification of Every Module, Against the Loader's Multiplayer Policy

**Status**: Accepted
**Date**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

## Context

A fix that changes only what the player sees (the minimap) behaves differently in a networked game than a fix that changes a game rule (the latitude formula). If every player runs the same rule change, the game stays in sync; if one does not, the players' games diverge. Saves raise a second problem: a fix that keeps state of its own must keep it somewhere.

The loader settles both questions, once, for every module (the loader's fix-state persistence and multiplayer policy (SDK-002 in civ4-mod-loader), over the descriptor fields of its module ABI (SDK-001 in civ4-mod-loader)). Summarised here, since that record is not reachable from this repository:

- **[binary]** The exe imports no `CvGame` or `CvMap` `read` or `write` symbol, so the main save stream does not cross a named boundary the loader can wrap. State is re-derived at load where possible; otherwise it lives in a sidecar file keyed to the SHA-256 of the save. In-stream chunks and mod script-data fields are ruled out: a chunk written into the mod's own serialisation makes the save unreadable without the loader, which is exactly the "Unreadable Save Game" failure seen with the in-source latitude change ([FIX-002: Latitude Delivery as a Loader-Injected Fix: a Mod-Agnostic Core and One Adapter per Game DLL](../fix/FIX-002-latitude-delivery.md)). Sidecars are not transmitted with network saves.
- Every module declares two descriptor fields. `effect` is `presentation` (changes only rendering, UI or diagnostics) or `gamestate` (changes a value or rule the game logic reads). `state` is `none`, `derived` (re-derived at load from data the save already holds) or `sidecar`. A module that lacks either is not loaded.
- The loader applies one policy to the pair: `presentation` modules run in single player and multiplayer; `gamestate` modules with `none` or `derived` run in single player and are off by default in multiplayer, on only by the profile's explicit per-module `multiplayer=on` (a `multiplayer` field of the module's profile entry, CMM-011 in civ4ml-manager, written into the generated `civ4ml.ini`), which logs a warning that every player must run the same module and configuration; `gamestate` modules with `sidecar` are off in multiplayer and cannot be overridden.
- The loader decides the mode per game at its session gate (SDK-002 item 6 in civ4-mod-loader; the owner's rule: "These should be able to run without multiplayer."): a `gamestate` module with `none` or `derived` that declares the `session-gate` need loads by default, asks the loader's session gate at each new map and load, and is inert in a network game unless the user set `multiplayer=on` in its section, the consent for network games. A `gamestate` module without that need also loads by default but cannot go inert: it runs in network games too, `multiplayer=on` gives it no protection, and the loader names it in one WARN line at load. In the loader's gate hotseat counts as single player and PBEM as network (a module may be stricter: item 6). The only network consent is the module's `multiplayer=on`; the loader has no profiles, so that key has one source. `gamestate` modules with `sidecar` are not loaded.

This repository writes the modules, so it is where each module's declaration is chosen and justified. The declaration is not checked by the loader: a module that declares `presentation` and changes a rule would run online unnoticed.

## Decision

We will classify every module in this repository against the loader's two fields, record the reason with the module, and hold the classification to review and tests.

1. Every module declares `effect` and `state` in its descriptor ([CEF-001: One DLL per Fix or Adapter, Built Against a Vendored, Hash-Verified SDK](./CEF-001-one-dll-per-fix-against-vendored-sdk.md)). The values and the policy they trigger are the loader's (SDK-002 in civ4-mod-loader); this repository does not define a vocabulary of its own.
2. A module is `presentation` only if it changes no value any game rule reads, including caches that feed a decision; when in doubt it is `gamestate`.
3. A `gamestate` module prefers `derived` to `sidecar`, because a `sidecar` module can never run online and cannot run at all until the loader's state primitives exist. A `gamestate` module with `none` or `derived` declares the `session-gate` need and acts on the gate's verdict at each game start, leaving the game's own behaviour in place when it is `inert` (the gate's verdict at each new map and at each load, reused at every later point of that game); review checks that it does. Every `gamestate` module in this repository declares the bit: without it the module would run in network games too, with no protection from `multiplayer=on`.
4. Every fix records its classification in its own documentation, with the reason, and a reviewer checks the reason against the code.
5. **Initial classifications**: the minimap fix ([FIX-001: Minimap Replacement, Suppressing the Engine's Whole-Map Texture Build and Drawing the Whole Grid Ourselves](../fix/FIX-001-minimap-replacement-whole-grid-view.md)) is `presentation`, `derived` (it re-derives an optional latitude row range at load; it keeps no palette, since the colour mode of FIX-001 item 3 reproduces the engine's sun lightmap of the terrain heightfield). A latitude adapter (FIX-002) is `gamestate`, `derived`, declares the `session-gate` need, asks the gate once per new map (in the pre-call of the exe's call into the map's `init`) and once at a load (after `setupGraphical` returns), and is active in single player and hotseat and inert in network and PBEM unless the user set `multiplayer=on`; an `inert` game keeps the game's own latitudes (the detour passes every plot through). Neither adapter's shipped default section carries a `multiplayer` key. The pak memory-mapping fix ([FIX-004: The Pak Memory-Mapping Key Is Honoured by Acting at the Engine's File Catalog Call](../fix/FIX-004-pak-mapping-key-honoured-at-the-catalog-call.md)) is `presentation`, `state = none`, by the owner's decision: it changes how archive bytes are read, not which. No comparison run was made and no multiplayer testing is being done. In one observation, gold and income differed slightly after five turns between a run with mapping and a run without it; whether two identical runs would differ is not known, and this stays an open observation. The minimap declares no gate bit. An adapter that changes a rule is `gamestate` by default ([CEF-003: Adapter Layout and Identity](./CEF-003-adapter-layout-and-identity.md)).
6. **The agent-automation module** (`modules/automation/`, released only as a separate developer package that no default profile lists; [CEF-005: The Agent-Automation Module: Absent from the Owner's Play Profile, Released Only as a Separate Developer Package](./CEF-005-agent-automation-module-separate-developer-package.md)) is **`gamestate`, `state = none`**, by item 2's "when in doubt" rule: it may quit or return to the menu, which a game rule can observe. It declares the `session-gate` need (item 3) and reads the session kind itself on every tick; its console pump runs in single player and hotseat, and its commands act only in single player (hotseat is refused for commands). Its classification and refusals are CEF-005 item 9; its default section never sets `multiplayer=on`.

## Consequences

### Positive
- The risk of each fix to a networked game is stated once, in the descriptor, with a reason a reviewer can check, and enforced by one component.
- A presentation fix reaches every player without coordination.
- No second vocabulary or policy exists to drift from the loader's.

### Negative
- A `gamestate` module is unavailable online by default even where every player has installed it; with the override, a mismatched configuration between players is the user's risk.
- A gate-aware module's correct behaviour in a network game rests on its honouring the verdict; the loader backs it only by hiding its capabilities and refusing its map reads while inert. Review and tests check the rest.
- The classification is a declaration; a wrong `presentation` is caught only by review and tests.
- A save loaded without the loader gets stock behaviour for a `gamestate` fix, silently. That is a known limit of re-deriving, not a fault, and each fix's documentation must say so.

## Alternatives Considered

### Alternative 1: A classification and policy of this repository's own
**Description**: Define the vocabulary and the multiplayer rule here, as an earlier draft of this record did.
**Pros**: The fix repository controls the rule its fixes live under.
**Cons**: The loader enforces the policy, so a second definition here can only drift from the one that runs.
**Rejection Reason**: One source of truth, in the component that enforces it.

### Alternative 2: A single flag, "multiplayer safe"
**Description**: Each module declares one boolean.
**Pros**: Simpler to declare.
**Cons**: Hides why a module is safe or unsafe, and merges the two independent questions (does it change rules; does it keep state) whose combination is the one that decides.
**Rejection Reason**: The loader's two-field form already answers both.

### Alternative 3: Write state into the save stream so multiplayer works
**Description**: Persist module state inside the save.
**Pros**: Stateful modules would travel with a network save.
**Cons**: Makes the save unreadable without the loader.
**Rejection Reason**: Ruled out by the loader's persistence decision (SDK-002 in civ4-mod-loader).

## Verification Obligations

| # | Obligation | State | Evidence |
|---|---|---|---|
| 1 | A test, per module, that its descriptor carries both fields with the documented values | **met** | `tests/minimap/test_module.cpp`, `test_the_descriptor_matches_cef_002_item_5` (`make test`): effect `presentation`, state `derived`; through the loader's own host, `test_the_host_reads_back_the_descriptor_of_cef_002_item_5` and the refusal tests for a missing `effect` or `state` (`make test-loader-hosted`); the adapters and the automation module have the same descriptor tests |
| 2 | A test with the loader's fake host where the same save loads with and without a `derived` module | **met at host level; in game: met by the standing-aside pair of 2026-12-14 (accepted as sufficient by the owner, 2026-12-14), see below** | `test_the_same_save_loads_to_identical_gamestate_with_the_minimap_enabled_and_disabled` (`tests/loader-hosted/test_loader_hosted.cpp`; `make test-loader-hosted`, part of `make check`) runs the loader's production module host twice over the same synthetic save, once with `[minimap] enabled=true` and once with `enabled=false`, after checking that the two runs are what they claim (enabled: running with its two detour claims; disabled: off by configuration, no claims). The gamestate block (24 bytes: map size and per-plot-type counts) lives in the fixture arena, in the mod image's data where a stray module write could reach it, and is compared **by value** against counts derived independently from the save's own pattern and between the two runs. Controls that can fail: `test_the_gamestate_check_fails_when_a_stray_write_hits_the_block` and `test_the_write_confinement_check_sees_a_stray_write` (with the module off nothing else in the arena changes; with it on every changed byte lies inside the two detour windows or the trampoline-pool pages the host sealed) |
| 3 | Each fix's documentation gives its classification and the reason, and the reason matches the code | **met in part** | `modules/minimap/README.md` states `presentation` and `derived` with the reason. The module writes only the engine's own render state (its scale global and the pixel buffer of the minimap texture) and nothing a game rule reads `[inferred from the reading in FIX-001; no test proves a rule does not read the buffer, which the world view's terrain shader does: a rendering effect, not a rule]`. Closing it needs a reviewer's explicit reading of the buffer's other readers |

**Limits of row 2.** (1) "Without" is the module present but switched off by `enabled=false`, not its DLL absent from the folder; (2) "the save" is a synthetic pattern fed to a fake mod, not a game save; (3) the module's two detoured functions (texture create and fill) do not execute in the host, so the test shows that installing the module and switching it off cannot change what a load produces, and does not show that running the replacement fill leaves the gamestate alone. That last point rests on the classification's reasoning (row 3) and on the in-game runs of FIX-001 as presentation evidence: with the module disabled through `civ4ml.ini` the same marker saves loaded, the overlay markers passed 5 of 5 and the 204-row picture matched the no-loader picture `[observed: run log; observed: capture compare]` (Steam only; the FIX-001 ledger, row 11). No map size or plot-type count was read through the read-only REPL with the module on and off in game before 2026-12-14; the pair that run made is below. Saves made without the loader loaded under the module on both builds, and a save written in a run with the module installed was loaded afterwards by a different build of the module on both builds `[observed: run log]`.

**In-game pair, 2026-12-14 (Steam build, a test profile run; run folder `work/profile-runs/wpf-20261214c`).** One save made in game at 144x96, loaded twice in the same test profile, once with the minimap module listed and once with it unlisted (its DLL absent from the folder); the read-only map dump of each was compared by `civ4-test spike mapdiff`. Both loads gave the same game fingerprint, and the result is EQUAL: 0 of 13824 plots differ, in every field of the dump (plot type, terrain, feature, bonus, river, improvement, route, owner and start) [observed: run log]. **What it shows and what it does not.**

- At 144x96 the minimap module **stands aside**: the log has no `create takes over` line and the engine's own create ran. The pair therefore shows that an installed module that stands aside leaves the loaded map unchanged. It does **not** exercise a takeover, and it is not evidence about the replacement fill.
- A pair that does exercise a takeover cannot have a stock leg. A takeover needs a map taller than 204 rows, and the stock engine crashes loading such a map. The first run (run folder `work/profile-runs/wpf-20261214b`) saw it at 232x224: with the module unlisted the game died during the load, at the menu, about 16 s after the launch; the link from that crash to the documented cause (FIX-001) is `[inferred]` from the timing and the missing module `[observed: run log]`. **Save rule:** an OFF leg that means "DLL absent" needs a save at most 204 rows tall. The only other reading of OFF is the one of row 2's first limit, `enabled=false` (the module present and switched off), which keeps the module's takeover path out of the load and so can run on a taller map.
- **Owner decision, 2026-12-14:** the standing-aside pair at 144x96 is accepted as sufficient for the in-game part of this row. An `enabled=false` OFF leg on a takeover-size map is not wanted, and OFF stays "DLL absent". The takeover itself remains covered at host level only (the fake-host test above, limits (1) to (3)).

## References

- Depends on the loader's module ABI and descriptor (SDK-001 in civ4-mod-loader), fail-safe policy (CML-004 in civ4-mod-loader) and fix-state persistence and multiplayer policy (SDK-002 in civ4-mod-loader).
- Related to [CEF-005: The Agent-Automation Module: Absent from the Owner's Play Profile, Released Only as a Separate Developer Package](./CEF-005-agent-automation-module-separate-developer-package.md) (item 9 there states the automation module's classification).
- Related to [CEF-001: One DLL per Fix or Adapter, Built Against a Vendored, Hash-Verified SDK](./CEF-001-one-dll-per-fix-against-vendored-sdk.md), [FIX-001: Minimap Replacement, Suppressing the Engine's Whole-Map Texture Build and Drawing the Whole Grid Ourselves](../fix/FIX-001-minimap-replacement-whole-grid-view.md), [FIX-002: Latitude Delivery as a Loader-Injected Fix: a Mod-Agnostic Core and One Adapter per Game DLL](../fix/FIX-002-latitude-delivery.md), [FIX-004: The Pak Memory-Mapping Key Is Honoured by Acting at the Engine's File Catalog Call](../fix/FIX-004-pak-mapping-key-honoured-at-the-catalog-call.md), [CEF-003: Adapter Layout and Identity, Disable on Mismatch](./CEF-003-adapter-layout-and-identity.md).
- The cited civ4-mod-loader records (prefixes CML, HOST, SDK and HOOK) are in the civ4-mod-loader repository and are not reachable from this repository. What this record relies on from them is summarised in the Context: the two descriptor fields, their values, the multiplayer policy table and the pre-detection defaults.

## Metadata

- **Owner**: Project maintainer
- **Approved By**: Matt Modene (the maintainer), 2026-12-02

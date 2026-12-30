# CEF-003: Adapter Layout and Identity, Disable on Mismatch

**Status**: Accepted
**Date**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

## Context

The loader separates two kinds of fix (the loader's target-location ladder (HOOK-003 in civ4-mod-loader)). A **mod-agnostic** fix is expressed entirely at a boundary: exe internals, exe-to-DLL export calls, DLL-to-exe interface calls, or vanilla-inherited Python names, with mod objects treated as opaque. A **per-mod adapter** changes a mod's internal logic, formula or data layout, and so depends on that mod's build. The ladder for locating targets in a mod is: (1) the exported interface and exe-owned vtables, (2) the Python layer, (3) a symbol map derived from the user's shipped PDB, (4) DLL-class vtables (usable only through the PDB), (5) per-build hashed byte signatures, last resort and only in adapters.

Adapters depend on facts that change with each mod build, so each needs to say which builds it supports and what it needs from the loader. Three constraints apply, from the loader's records (summarised; see References):

- Nothing derived from a mod's PDB is ever published; each user derives the map from their own copy, and the loader caches it at start-up and selects it by the DLL's GUID and age (the loader's PDB symbol maps (HOOK-004 in civ4-mod-loader)).
- Byte signatures are published only hashed, with a minimum window, and deriving one means disassembling the mod's DLL, which is allowed only under the maintainer's extended permission, per mod, and lapses on objection (the loader's scope (CML-001 in civ4-mod-loader) and publication rule (CML-002 in civ4-mod-loader)). That permission covers mod-DLL work without a per-mod step.
- The fix must never crash the game: a mismatched build must leave the mod unmodified (the loader's fail-safe policy (CML-004 in civ4-mod-loader)).

Caveman2Cosmos (C2C) is the first case ([FIX-002: Latitude Delivery as a Loader-Injected Fix: a Mod-Agnostic Core and One Adapter per Game DLL](../fix/FIX-002-latitude-delivery.md)): its adapter is PDB-located with a verified plan, because the mod ships a PDB (items 2 and 4, FIX-002). The stock-game adapter is the other, and has an identity set.

## Decision

We will keep adapters apart from mod-agnostic fixes, make every adapter either declare an **identity set** and, where it uses PDB-map symbols, a **symbol request list**, locate its sites through a **PDB-located verified plan** (a mod DLL that ships a PDB) or by a verified **scan** (a mod DLL that ships none), and make every adapter **disable itself on any mismatch**.

1. **Layout.** Mod-agnostic fixes: `modules/<id>/`. Per-mod adapters: `adapters/<mod>/<id>/`. An adapter is its own DLL ([CEF-001: One DLL per Fix or Adapter, Built Against a Vendored, Hash-Verified SDK](./CEF-001-one-dll-per-fix-against-vendored-sdk.md)) and is never merged into a mod-agnostic module.
2. **An identity set, a scan or a PDB plan.** An adapter has exactly one of three gates.
   - **An identity set** (the stock adapter). The adapter declares the mod builds it supports by the loader's identity model: the DLL's CodeView GUID and age, and the export set that recognises the mod (the loader's mod-DLL interception (HOST-003 in civ4-mod-loader)). A DLL whose identity is not in the set, or whose identity cannot be read, does not match. **Each entry also records every build-specific layout fact the adapter reads at run time** (owner): where an adapter reads a field of a game object, the entry carries that field's byte offset, taken from the build's own binary (its PDB type information where the PDB ships, otherwise the DLL's own code) and labelled `[binary]` where it is recorded; a build for which an adapter needs such a fact and has none is not in the set (FIX-002 item 3, for the latitude adapters' plot row offsets: 6 for the stock builds, `[binary]`).
   - **A verified scan** (a mod DLL that ships no PDB and must work across versions). **A scan-located adapter has no identity set and no mod-folder scope.** It is started if configured and attempts its sites in whatever mod DLL loads; the GUID and age are log context only. A build-specific layout fact belongs to the **window** that verifies it, not to a build: the adapter carries one `{hashed window, row offset}` pair, patched only when the window matches exactly once in the user's DLL (the window's unmasked displacement is the field's offset). It carries ONE pair, for the latest tested build (owner: "I would like this to work on the current latest C2C version and all future version so long as nothing changes to break it. We can work on multiple patch/attach mechanisms based on detected mod version later. It's fine to have potential brittleness for now."); older builds, a multi-variant table and version-based attach are deferred, not decided. The owner's words on which mods it applies to: "It attempts to load if it's configured. Period." and, on a build nobody has examined: "It should run no matter what. If there's an issue, log it and notify the user. We should presume it works on any version on or after we test and update it if anything changes." And: "That patch should be part of the module, not a standalone process we have to do every time. If it doesn't work after a C2C update, then it doesn't work and we have to figure out why and update the module." No adapter built here uses this form.
   - **A PDB-located verified plan** (a mod DLL that ships a PDB, the Caveman2Cosmos family). The adapter declares no identity set and no mod folder scope (the loader's `mod-adapter` role, `mod_scope=any`, a sidecar `mods` list), locates each target by its PDB symbol, takes each field offset and type from the map (`field_offset` and `field_info`), and applies a feature only when the map matches the DLL (the GUID and age rule), every site of the feature verifies (its entry window hashed at the symbol, before any write) and every field type is the one the adapter declares. A build-specific layout fact is read from the user's own map at run time, never from a table in code; this replaces the per-build offset rule for such an adapter. The owner's words above ("It attempts to load if it's configured. Period.", "It should run no matter what. If there's an issue, log it and notify the user.") stand for this form unchanged. An adapter may keep a list of **confirmed builds** (audited ones) so that it can say whether the running build is one it was checked on; an option decides whether an unconfirmed build runs it (default and wording are set in the adapter's own record).
3. **Symbol request list.** An adapter that uses PDB-map symbols (rank 4) declares the symbols it needs by name; the loader's local PDB-map tool writes into the user's own map file only those RVAs (HOOK-004 in civ4-mod-loader). A scan-located adapter has none and needs no PDB map; a PDB-located adapter declares one (it is merged with the other modules' lists into one map per DLL by the manager, CMM-013 in civ4ml-manager). No adapter ships a map, an address or a signature derived from the mod's DLL other than a hashed signature (CML-002 in civ4-mod-loader).
4. **One locator per target, fixed at design time.** An adapter's design fixes the locator of each target: PDB symbols and fields (rank 4) where the mod DLL ships a PDB; hashed windows at fixed RVAs (rank 6) for a DLL with no PDB that does not change, under an identity set; a scan (rank 6, by scan) only for a mod DLL that ships no PDB and must work across versions. **There is no fallback from one locator to another at run time**, so a PDB adapter never scans and a scan adapter never reads a map (HOOK-003 item 7 in civ4-mod-loader). Rank 5 still requires the per-mod authorisation of item 7 first.
5. **Disable on mismatch.** For an adapter with an identity set: a missing PDB, GUID or age mismatch, a missing symbol, an unexpected byte at a claimed site, an unreadable map, or an unsupported loader ABI means the adapter does not load, logs why, and the mod runs unmodified (the loader's code-modification record (HOOK-001 in civ4-mod-loader); CML-004 in civ4-mod-loader). For a scan-located adapter the gate is the verified window instead: its disable reasons are `sig-not-found`, `sig-ambiguous`, `no-mod-dll` when no mod DLL loaded and `mod-not-ready` when one was mapped but never ready, each logged and **notified to the user** (SDK-001 in civ4-mod-loader). Both of these kinds: a patch is applied only when its hashed window matches exactly once and verifies (HOOK-001 item 1; the verify rule is not a strictness choice), a partial application is never left in place, and the mod runs unmodified otherwise. **A module whose sidecar `mods` is not `any` stands down the same way on a mod it does not suit** (`SDK-004 in civ4-mod-loader`, item 4; `CMM-011 in civ4ml-manager`, item 15): `c2c-latitude` says `mods=Caveman2Cosmos` and `bts-latitude` `mods=base`, so each reads the active mod's folder name from the host (the design requirement of `SDK-001 in civ4-mod-loader`, item 11.8), applies nothing on another mod and asks to be disabled with the reason `mod-not-supported`. That is what makes the manager's overridable pre-launch warning safe to override. The host reports the mod's folder name (ABI 1.1), and both latitude adapters read it through the loader's shared gate (`lib/fixkit/mod_gate.h`) as the first step of `module_init`; built and tested off-game. **The PDB form.** For a PDB-located adapter the gate is the verified plan, and a feature stands down alone, logged and notified (the module writes the `fix-not-applied` notice itself, on its WARN line; `mod-not-supported` carries none), with one of these reasons: `no-pdb-map` (no map selected for the DLL, which covers a user without the PDB), `symbol-not-found` (the map does not hold the symbol), `offset-miss` (the entry window does not verify at the symbol), `type-mismatch` (a field's type is not the declared one) and `mod-not-supported` (the module's own gate, `lib/fixkit/mod_gate.h`, when the sidecar `mods` says the mod does not suit it; the loader does not enforce `mods`). A map that lacks one name disables only the feature that needs it (HOOK-004 in civ4-mod-loader, per-entry misses). The reasons `sig-not-found`, `sig-ambiguous`, `no-mod-dll` and `mod-not-ready` stay for a scan-located adapter, and the identity-set reasons for the stock adapter. In every form a partial application is never left in place and the mod runs unmodified otherwise.
6. **Gamestate by default.** An adapter that changes a rule is classified `gamestate` ([CEF-002: Gamestate and State Classification of Every Module, Against the Loader's Multiplayer Policy](./CEF-002-module-state-classification-and-multiplayer-policy.md)) and follows the loader's multiplayer policy.
7. **Per-mod authorisation.** An adapter is added for a mod only when the maintainer has authorised work on that mod's DLL, and it is withdrawn if that mod's rights holder objects. Each adapter's documentation names the authorisation and its date (for the C2C adapter, the mod-DLL extension of 2026-11-28; for the stock adapter, the Civilization IV permission itself). This gate is this repository's own and is stricter than the loader's rule, which allows mod-DLL work under the extended permission without a per-mod step; the two do not conflict, since this one only adds a check. **Where the C2C adapter applies.** It declares no mod scope to the loader (`mod_scope=any`, the `mod-adapter` role), so the loader enforces no boundary for it. The module does: it runs only on the mods its `mods` list names, by the active mod's folder name, and stands down with `mod-not-supported` on any other (item 5). On a listed mod no build is excluded in advance (item 2). A mod joins the list only with its own authorisation. "until we find out otherwise" acts through the owner's configuration: if a mod's team objects, the owner unlists the adapter from the profile and applies.
8. **Mod-agnostic fixes never name a mod.** A fix that needs a mod's name is an adapter.
9. **A scan-located adapter announces its capability at `gamedll-ready`, not in `module_init`.** The adapter announces `latitude-rows/1` when the mod DLL is ready. A scan miss is an ordinary outcome and the loader commits the scan plan after `module_init` returns, so an announcement made at init would be visible to a map script until the next safe point dropped it. The loader delivers `gamedll-ready` only to a module that is still running, so a module whose scan was refused never announces; a refused announcement disables the module (`capability-refused`). The stock-game adapter announces at install. The same holds for a PDB-located adapter: its sites resolve and its plan commits after `module_init` returns.

## Consequences

### Positive
- A reader can tell from the path whether a fix depends on a mod build.
- A mismatched mod build degrades to stock behaviour, not a crash or a partial patch.
- No data derived from a mod's PDB or code is published; the map is built where it is used.
- The legal footing is recorded per adapter, so a lapse for one mod affects only that mod's adapters.

### Negative
- An adapter with an identity set is off for any build not in the set until it is extended, and one that uses PDB-map symbols needs a per-build map the user regenerates. A scan-located adapter needs neither: a mod update that leaves the located function unchanged needs no change here; one that changes it makes the adapter report "fix not applied" until a developer updates its pair, with the maintainer's permission.
- Inlined copies of a function are invisible to a PDB-based detour (a VC7.1 PDB records no inline sites) and may need disassembly of the mod's DLL to prove coverage, which is the most legally sensitive step.
- More structure than a single fix needs: identity set, request list and per-mod documentation for each adapter.
- A mod with no shipped PDB can only be reached by hashed signatures, which are brittle across builds and need disassembly to derive. The brittleness shows as a logged and notified "fix not applied", not as a refused build.
- The per-mod authorisation step slows the first adapter for each mod.
- A PDB-located adapter needs the user's PDB and the manager's map step (CMM-013 in civ4ml-manager): a user without the PDB gets none of its features. The step is built, and CMM-011 refuses `module-needs-pdb-map` for a play profile only when no listed loader stage carries the map tool.
- A new mod revision may inline a target into a caller the adapter does not detour, so a feature on an unaudited build may be only partly effective; it fails safe and never crashes.

## Alternatives Considered

### Alternative 1: Fold adapters into the fix directory with a flag
**Description**: Keep adapters under `modules/` and mark them per mod.
**Pros**: Less layout.
**Cons**: Hides the build dependency and the legal footing that differ from a mod-agnostic fix, and invites a "mod-agnostic" fix to pick up a per-mod special case.
**Rejection Reason**: The path should show the dependency.

### Alternative 2: One adapter per mod containing every fix for it
**Description**: A single adapter DLL per mod.
**Pros**: Fewer files.
**Cons**: Merges failure and authorisation boundaries; one fix mismatching would disable the others, and withdrawing one fix would mean editing the whole.
**Rejection Reason**: Breaks the one-DLL-per-fix boundary.

### Alternative 3: Ship pre-computed address tables per mod build
**Description**: Publish the addresses each adapter needs.
**Pros**: Convenient for users; no local map step.
**Cons**: Publishes data derived from a mod's PDB or code.
**Rejection Reason**: Ruled out by the loader's PDB-map and publication rules (HOOK-004 in civ4-mod-loader, CML-002 in civ4-mod-loader).

### Alternative 4: Probe at run time by pattern with no identity set
**Description**: Patch any build whose bytes match a pattern.
**Pros**: Adapts to unknown builds; no per-build or per-user setup.
**Cons**: An unlisted build would be patched on a pattern match alone.
**Outcome**: Rejected at first, as that is the failure the fail-safe policy exists to prevent, and then **adopted for scan-located adapters** (item 2) when the owner accepted the pattern match as the proof, on the loader's conditions: a masked, hashed window of the minimum length, exactly one match in the executable sections, and verify-then-write (HOOK-001; HOOK-002 item 1: signatures are the truth, the fingerprint a label). It stays rejected for any write without a unique verified match.

### Alternative 5: Keep the scan for the C2C adapter and add PDB adapters beside it
**Description**: Two C2C back ends, one scanning and one reading the map.
**Rejection Reason**: Rejected by the owner; a mod DLL that ships a PDB is located through it.

### Alternative 6: An identity set for the PDB-located form
**Description**: List the builds a PDB-located adapter supports.
**Rejection Reason**: It serves only builds a maintainer lists and forces a change per mod revision. It is kept only as an option a module may choose.

### Alternative 7: A PDB site first, a scan as the fallback
**Description**: Try the map, then scan.
**Rejection Reason**: Two locators for one target; the loader's location rule has no run-time fallback (item 4).

## Verification Obligations

| # | Obligation | State | Evidence |
|---|---|---|---|
| 1 | Spike S7: the loader sees the mod's DLL load before its entry point and logs its identity | **met** | Passed under Proton with Caveman2Cosmos: the load notification fired before the entry point and the loader logged the DLL's GUID and age first (HOST-003 in civ4-mod-loader, Spike Obligations) `[observed: run log]` |
| 2 | Spike S9: a pass-through boundary hook works with C2C active | **met** | Passed with C2C active, and again in an in-game run on the Steam build: the interposition was armed and counted calls, and an export-body detour was applied and counted calls (HOOK-003 in civ4-mod-loader) `[observed: run log]`. A second mod was not run |
| 3 | Off-game, with the loader's fake mod DLL: test each disable path and confirm the fake mod runs unmodified | **met** | The loader's own suite proves its mechanism (a stand-in `CvGameCoreDLL.dll` recognised by name and export set, a renamed DLL still recognised, an absent export disabling only the module that needs it with one ERROR line, interposition affecting only exe callers and an export detour also internal ones; HOOK-003 in civ4-mod-loader) `[observed: test run, off-game]`. The adapters' own disable paths are tested natively and through the loader's module host (`tests/loader-hosted/test_c2c_latitude.cpp`, `test_bts_latitude.cpp`): an identity outside the set, an unverifying window, a missing, unreadable or other-age map, a loader without the Python bridge, and for the PDB-located adapter a name the map does not hold and a field of another type, each leaving the images byte-identical and nothing announced. The identity sets of the two adapters share no entry (a test proves it) |
| 4 | Documentation check: each adapter names its authorisation and its date | **met** | Each adapter has its own authorisation document (item 7: the maintainer's exception of 2026-11-28 and its extension to mod DLLs the same day, and the Civilization IV permission itself for the stock DLL) |

`[observed: loader log]` The scan form ran in game once, on the C2C adapter before it used the PDB route (the owner's live launch on C2C r11689): `module=c2c-latitude held reason=mod-adapter` at init; `located target=mod-dll by=scan matches=1 pass=aligned ms=177`; the three interpositions (`CvMap::init`, `reset`, `setupGraphical`); `applied plan=mod-dll items=4 ctx=C armed=3 no_answer=0`; no `refused` line and no WARN or ERROR line. The scan's refusal reasons (`sig-not-found`, `sig-ambiguous`, `no-mod-dll`, `mod-not-ready`) were not seen in game. The PDB-located form ran in game on the C2C adapter on 2026-12-22 and stood down with `no-pdb-map` in a session without the map (FIX-002, Verification Obligations, which also lists what stays open; latitude parity in play is FIX-002's acceptance).

The loader's PDB-map record (HOOK-004 in civ4-mod-loader) is Accepted (2026-12-16). Items 3 and 4 lean on its map format and tool for an adapter that uses rank 4; the stock adapter uses an identity set, and the C2C latitude adapter uses the PDB route (FIX-002).

## References

- Depends on the loader's fail-safe policy (CML-004 in civ4-mod-loader), publication rule (CML-002 in civ4-mod-loader), mod-DLL interception (HOST-003 in civ4-mod-loader), target-location ladder (HOOK-003 in civ4-mod-loader) and PDB symbol maps (HOOK-004 in civ4-mod-loader).
- Related to the loader's code-modification record (HOOK-001 in civ4-mod-loader) and scope (CML-001 in civ4-mod-loader).
- Related to [CEF-001: One DLL per Fix or Adapter, Built Against a Vendored, Hash-Verified SDK](./CEF-001-one-dll-per-fix-against-vendored-sdk.md), [CEF-002: Gamestate and State Classification of Every Module, Against the Loader's Multiplayer Policy](./CEF-002-module-state-classification-and-multiplayer-policy.md), [FIX-002: Latitude Delivery as a Loader-Injected Fix: a Mod-Agnostic Core and One Adapter per Game DLL](../fix/FIX-002-latitude-delivery.md).
- The cited civ4-mod-loader records (prefixes CML, HOST, SDK and HOOK) are in the civ4-mod-loader repository and are not reachable from this repository. What this record relies on from them is summarised in the Context: the mod-agnostic rule and the ladder, the identity model, local PDB maps, the hashed-signature rule, the per-mod permission and its lapse, and the never-crash policy.

## Metadata

- **Owner**: Project maintainer
- **Approved By**: Matt Modene (the maintainer), 2026-12-02

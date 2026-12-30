# civ4-engine-fixes Graph

**Purpose**: The layered traceability graph of civ4-engine-fixes: decisions, requirements, design and implementation.
**Last Updated**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Identity

- **graphId**: `fcbda3c5-ca18-49ce-96af-b028b9827858`
- **Alias**: `civ4-engine-fixes`
- **Decision records**: `docs/architecture/adrs`
- **Location root**: the repository root. Provenance units are repository-relative.

## Layers

| Layer alias | Kind | Rank | Concern | Nodes |
|---|---|---|---|---|
| `req-cef-module-layout` | Requirement | 0 | CEF-001 one DLL per fix, vendored SDK | 6 |
| `req-cef-state` | Requirement | 0 | CEF-002 state classification | 5 |
| `req-cef-adapters` | Requirement | 0 | CEF-003 adapter layout and identity | 9 |
| `req-cef-sidecar-merge` | Requirement | 0 | CEF-004 the per-module metadata sidecar and its agreement check (part A, items 1 to 7) and the one-section-per-module default configuration merge (part B, items 1 to 6): one node per item, `cef-004.a1` to `cef-004.a7` and `cef-004.b1` to `cef-004.b6`, with the options check of item 5 as its own node `cef-004.a5-options` (added 2026-12-17, built 2026-12-20) | 14 |
| `req-cef-automation` | Requirement | 0 | CEF-005 the agent-automation module, off by default and released only as a separate developer package (one node per decision section, not per item) | 18 |
| `req-fix-minimap` | Requirement | 0 | FIX-001 minimap replacement | 9 |
| `req-fix-latitude` | Requirement | 0 | FIX-002 latitude delivery as a loader-injected fix (one node per decision item) | 11 |
| `req-fix-pak` | Requirement | 0 | FIX-004, the key honoured at the catalog call, and FIX-003 (superseded) (one node per decision item) | 14 |
| `req-cef-test-stage` | Requirement | 0 | CEF-006 test artefacts are `kind=test` stages, referenced only by a test profile | 4 |
| `req-cef-harness` | Requirement | 0 | CEF-007 the test harness installs nothing and applies manager profiles | 4 |
| `design-cef-framework` | Design | 10 | module framework and adapter components | 9 |
| `design-fixes` | Design | 10 | the individual fix designs | 5 |
| `decisions` | Design | 10 | one Decision node per ADR and its `Governs` edges (CEF, FIX and AUT records) | 16 |
| `impl-cef-build` | Implementation | 20 | the build, gates, vendored loader set, signature table, agent test harness and the module sidecars with their check (`impl.module-sidecar-check`) | 8 |
| `impl-cef-minimap-shell` | Implementation | 20 | the shared fix library and the minimap module shell | 2 |
| `impl-fix-minimap` | Implementation | 20 | the minimap fix's portable core and its overlay-alignment analysis tool | 11 |
| `impl-fix-latitude` | Implementation | 20 | the latitude core library, its trigger phases and load trigger, the two latitude adapters and the in-game session tools (FIX-002), tested off-game and observed in game | 6 |
| `impl-fix-pak` | Implementation | 20 | the pak memory-mapping root-cause trace (FIX-003) and the pak-mapping module (FIX-004) | 2 |

The repository holds source and a build, so the graph has five implementation layers (owner decision; the layer files and `GetGraph` hold the counts). Each implementation node lists the files that carry it, as `locations`, and cites the requirement or design node it realises through `references`.

## Rules in use

- **Governs.** Each `Decision` node cites its ADR as its first provenance entry and has a `Governs` edge to each component the record governs. The graph stores no status.
- **Decomposes.** Each component decomposes the requirements it realises.
- **Satisfies.** Each `Decision` node holds a `Satisfies` reference to the requirement nodes derived from its own record. `dec.cef-004` satisfies the nodes of `req-cef-sidecar-merge` and no longer references `cef-001.4` (CEF-001's item, which CEF-004 depends on but does not derive from). `cef.module-sidecar` decomposes the sidecar items and `cef.module-build-layout` the staging and merge items of that layer, and `impl.module-sidecar-check` and `impl.cef-build-gates` implement those two components.
- **Marks.**
  - `notYetImplemented`: `fix.minimap-generator` (the device's maximum texture size is not read and block-sampled plans are not drawn on the direct route; the rest is built); requirement `cef-005.e`. `cef.module-sidecar` and requirement `cef-004.a5-options` no longer carry it (2026-12-20): the check that a module's `option_get` keys are exactly its declared options is built (`make check-option-reads`, on `impl.module-sidecar-check`). The marks were re-read against the code and the records on 2026-12-17: `fix.minimap-suppression` no longer carries one, its detours, gate and failure policy being built and the overlay-alignment test met on Steam (FIX-001 ledger row 12). `fix.latitude-delivery` (FIX-002) no longer carries it: its core and two adapters are implementation nodes (`impl.latitude-core`, `impl.c2c-latitude-pdb-route`, `impl.bts-latitude-adapter`; `impl.c2c-latitude-adapter` is kept as the superseded scan-located form), with the core's trigger phases (`impl.latitude-load-trigger`, contained by the core) and the in-game session tools (`impl.latitude-session-tools`). They were built and tested off-game and then run in game on 2026-12-03; the adapters depend on the core. The node and edge prose states what was observed, and the gaps stay in FIX-002's ledger.
  - `intentional`: requirements `fix-003.2` to `fix-003.5` (dated 2026-12-28), duties of the superseded record that no code of its own realises.
  - AUT-006, the deterministic two-run replay, is built (`impl.replay-harness`), so `cef.replay-harness` and its requirements carry no mark. `dec.aut-006` governs `cef.replay-harness` and `cef.automation-module` and satisfies the `aut-006.*` requirements, which sit in `req-cef-automation` beside the CEF-005 nodes.
- **Supersession.** A `Relates` edge labelled `supersedes` runs from the newer decision to the older (`dec.fix-004` to `dec.fix-003`).
- **FIX-003 and FIX-004 marks (2026-12-28).** `fix.pak-mapping`, `fix-004.1` to `fix-004.9`, `fix.pak-mapping-investigation` and `fix-003.1` carry no mark: the trace was made and the release module is built and ran in game on Steam that day and on GOG on 2026-12-29 (a long session untested: FIX-004 obligations). The graph has no mark for verification; what was seen in game is in the records. `fix.pak-mapping-investigation` is governed only by the superseded `dec.fix-003`, which `ValidateGraph` reports as `governed-by-retired`.
- **Typing.** Every `Component` node carries `elementType` `Component`.
- **Optional, later.** An external reference from `cef.vendored-sdk` to `sdk.module-abi` in the civ4-mod-loader graph. It is not written yet.

## Files

`graph.json`, one `*.layer.json` file per layer and `graph.state.json` (the pins of records to the content hash of the documents they cite; committed by convention). The graph-manager server writes them, and they are never hand-edited. This `INDEX.md` is hand-authored.

## Validation

Use the graph-manager tools `ValidateGraph`, `GetCoverageFindings` and `CheckProvenanceAndLocations`. This repository enforces no graph gate.

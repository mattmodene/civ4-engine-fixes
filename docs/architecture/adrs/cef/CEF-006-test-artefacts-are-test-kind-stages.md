# CEF-006: Test Artefacts Are Stages of a Third Kind, Referenced Only by a Test Profile

**Status**: Accepted
**Date**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

## Context

The minimap module has a test build: the terrain oracle and the Steam probe are compiled in under `CIV4CEF_TEST_BUILD` (FIX-001 item 13), the fill trace and the per-fill timing marker are test-only, and the build exists so that an in-game run can check the module's maths against the engine's own. A test build must never reach a player. The repository's release guarantee is that no test-marked byte is in a for-play stage, a developer stage or a release archive, and `check-no-oracle` holds it by refusing the oracle's marker and log strings.

Two forces make a plain "build with a flag" insufficient. First, the owner wants what is played and tested with to be the latest build ("I do want what I play and test with to be the latest we're working with", 2026-12-13), so the release build and the test build must both be current at the same time; a single shared output file that one build overwrites for the other cannot give that. Second, the owner ruled out a separate install recipe for tests: "Either something is configured in a profile to install, or it isn't" (2026-12-13). A test build therefore has to be something a profile can list, installed by the one installer (civ4ml-manager, CEF-007), and removed the way anything else a profile stops listing is removed.

The loader's stage format (HOST-007 in civ4-mod-loader) names the stage kinds a consumer accepts. This record needs a third kind word, `test`, beside `for-play` and `developer`, and a profile purpose that decides which kinds a profile may reference (CMM-011 in civ4ml-manager). The loader's and the manager's records are cited by identifier only (CEF index, "Citing the loader's records").

## Decision

We will stage every test artefact as a **`kind=test` stage**, built into its own directory and staged at its own path, and only a profile whose purpose is `test` may reference one. The release guarantee is restated on that basis and is held in four layers.

1. **The kind.** HOST-007 in civ4-mod-loader takes a third kind word, `test`. A test stage holds test modules (each with its sidecar) and no loader-level file: the loader set is always a for-play stage's, and a test shim would be a new decision, not an allowance, with the loader's stage rules otherwise applying. Its marker attests "test content, never for play". A reader that does not know the word refuses the stage as `wrong-kind`, the fail-safe direction, as for `developer`.
2. **The build.** `make build TEST_BUILD=1` writes `build/test/`. The release build in `build/` and the test build coexist, so both are current at once. The test build never shares an output path with the release build.
3. **The stage.** `make stage-test` refreshes `stage/test` in place (CEF-004 part A item 3): `civ4ml/modules/minimap.dll` (the test build), its test sidecar (the release sidecar plus the test-only option `probe-scan`, `exposure=hidden`, with its own title and summary), the default configuration input, **the test-only `reset-trace` module** (`civ4ml/modules/reset-trace.dll`, its own test sidecar and default section), `stage.ini` with `kind=test`, and `MANIFEST.sha256`. A new gate, `check-test-stage`, requires the oracle marker on the staged DLL (`tools/check-no-oracle.py --require`), so a stage that claims to be a test stage but holds a release DLL fails. `make selftest-oracle-gate` extends to it.
4. **Who may reference it.** A test stage's module has the same name as the release module (`minimap`), so a test profile that lists it names the stage per module (CMM-011 in civ4ml-manager), and an unnamed duplicate is `ambiguous-module`, never a precedence rule. Only a profile with `purpose=test` accepts a `kind=test` stage; a play profile refuses it as `wrong-kind`. The harness writes only test profiles and never edits a play profile (CEF-007). **A test profile may also list a for-play stage, and a test stage may carry only the files a run needs beside a for-play module.** A test profile may also list a stage of any other kind a test profile accepts, a for-play stage included, naming it per module. That is how a run exercises the release bytes: the two-run replay check of the Great Projects work runs the release build of `ext-c2c` inside a test profile (owner decision, 2026-12-20), because a replay equality shown on a build with marks and a flip compiled in says nothing about the build a player runs. Listing a for-play stage in a test profile does not make it a test artefact: the stage is its producer's for-play stage, unchanged and holding no test byte, and the four layers of item 5 neither weaken nor change. A `kind=test` stage may carry no module and only the files a run needs beside a for-play module, a PDB map for one (a map-only test stage, staged by its producer as `kind=test`, `kind` being the only guard the manager reads). Such a stage is test bytes in the sense of item 5, so a play apply removes it. A for-play stage never carries a map (CMM-015 in civ4ml-manager, the maps a stage may carry), so a map-only test stage is how a run places one for a for-play module; the manager places a map-only test stage's maps when the profile lists the stage (CMM-015 item 2 in civ4ml-manager). The harness's profile writer lists a for-play stage per module in a test profile; a two-run replay ran `ext-c2c` from the `stage/play` of civ4-engine-extensions, with its map-only test stage listed, and the module read `active` in both passes of every comparison (2026-12-24) `[observed: run log]`.
5. **The release guarantee: no test-marked byte in a for-play stage, a developer stage or a release archive.** It holds in four layers:
   - `stage-play`, `stage-automation` and the release target run `check-no-oracle` (and `check-no-automation`) and refuse `TEST_BUILD=1`; the gate rejects a DLL holding the oracle, the probe, the fill-trace marker `CIV4CEF-TEST-FILL`, the trace marker `CIV4CEF-TEST-TRACE`, the device-reset trace field ` reset n=` or the `testbuild-` needle, and its selftest proves each (ASCII and UTF-16).
   - `tools/release.py` refuses any `kind=test` stage and any oracle marker in either archive, nested archives included, and `make selftest-release` plants each (CEF-005 item 6).
   - civ4ml-manager refuses a test stage in a profile that is not a test profile (`wrong-kind`).
   - Applying any play profile replaces or removes every installed file whose source stage kind was `test`, so test bytes never outlive the next play apply. `status` and the manager's play screen show a "test build installed" notice while a test profile is applied.
6. **The accepted gap.** The manager stays bytes-blind (CMM-001 in civ4ml-manager, item 2): it reads the stage's kind, never a DLL's contents. The content check is the producer's (layers 1 and 2) and the kind's (layers 3 and 4); it is not mirrored in the manager.
7. **FIX-001 item 13 is restated on this basis**: the oracle and the probe live only in the test build, which is only ever a `kind=test` stage.

8. **The device-reset trace is a test module of its own, `reset-trace`.** It logs `CIV4CEF-TEST-TRACE reset n=<n> at=<enter|exit>` around each call of the renderer's `NiDX9Renderer::Recreate`, the only place the game calls `Reset` on the D3D device, through the loader's detour primitive, so that FIX-001 ledger row 24 observes a reset instead of inferring it (`session_checks.py trace-reset`). It is a separate module, not part of the minimap's test build, so a refused detour or a missing window affects only it and never the minimap's fix path (a miss is one WARN, `reset trace off reason=...`, and the module idles). Its DLL rule exists only under `TEST_BUILD=1`, so `DLLS`, the release gates, the size budget file and `make release` never see it; it holds the oracle marker so `check-test-stage` accepts it, and the release gates reject its strings (item 5). It finds the routine by the committed GOG window (`testbuild-trace-recreate`, by table) or, on Steam, by a run-time scan of the `.text` that needs exactly one match. Because the loader gives exe `site_verify` only after `code-ready`, the module declares `needs=after-code-ready` (ABI 1.2), so the loader holds it and starts it as soon as `code-ready` is delivered, with no mod-DLL write permission and no dependence on a mod DLL; a reset before that point is not traced. Run profiles list it from the test stage (`--module reset-trace@test`) beside the minimap.

The automation module is not a test artefact. It stays a developer stage, listed by a developer profile or a test profile (CEF-005).

## Consequences

### Positive
- The release build and the test build are both current, at fixed stage paths, and a test profile names both without a copy or a swap.
- A test build installs and is removed by the same installer and the same reconcile as everything else; there is no separate recipe, no test manifest and no overwrite guard on a shared build file.
- The release guarantee has four independent layers, and the last one (play applies replace test bytes) means the owner's folder returns to what they play without a cleanup step.

### Negative
- A third kind word touches the loader's stage format and its conformance corpus, and every stage reader.
- The manager cannot detect a test build whose stage was mislabelled as for-play; only the producer's gates can, and a stage built by hand or by another tool is outside them.
- Two build directories and one more stage target are more output to keep current; `civ4-test profile apply --restage` rebuilds all of them (CEF-007).
- A test sidecar and a release sidecar for one module name must be kept consistent in everything but the test-only options.

## Alternatives Considered

### Alternative 1: Test bytes in a for-play stage behind a flag
**Description**: One stage, with the test DLL selected by a profile or a configuration key.
**Pros**: No third kind.
**Cons**: It breaks the producer guarantee that a for-play stage holds no test byte, which the loader's stage record rests on (HOST-007 item 3 in civ4-mod-loader).
**Rejection Reason**: The guarantee is the point.

### Alternative 2: A separately named test module beside the release module
**Description**: `minimap-test.dll` installed beside a disabled `minimap.dll`.
**Pros**: Both are present at once; no per-module stage choice.
**Cons**: Both detour the same engine functions, and it reintroduces an installed-but-off module, which the owner rejected.
**Rejection Reason**: Two DLLs for one fix, one of them dormant.

### Alternative 3: One shared build output guarded by a manifest of the last build
**Description**: Release and test builds both write `build/minimap.dll`, and a manifest records which one the file is, refusing a stage of the wrong one.
**Pros**: One build directory.
**Cons**: Only one is current at a time, so what is played and tested with cannot both be the latest, and the guard is a convention of the builder rather than a property of the artefact.
**Rejection Reason**: It cannot satisfy the owner's "latest" rule, and a kind marker on the stage is a stronger guard than a manifest beside the build.

### Alternative 4: A harness overlay that swaps the test DLL under the harness's own ledger
**Description**: The manager installs the release module and the harness replaces the DLL for a run.
**Pros**: No change to the stage format.
**Cons**: Two installers act on one file, which is the conflict the owner removed (CEF-007).
**Rejection Reason**: One installer.

## References

- Depends on the loader's stage format and its stage kinds (HOST-007 in civ4-mod-loader), the module sidecar (SDK-004 in civ4-mod-loader) and the vendored stage checker (CEF-004 part A item 4).
- Depends on civ4ml-manager's profiles and reconcile (CMM-011 in civ4ml-manager: purposes, the per-module stage, the replace-on-play rule) and its bytes-blind scope (CMM-001 in civ4ml-manager, item 2).
- Related to [FIX-001: Minimap Replacement, Suppressing the Engine's Whole-Map Texture Build and Drawing the Whole Grid Ourselves](../fix/FIX-001-minimap-replacement-whole-grid-view.md) (item 13, the oracle and the probe), [CEF-004: Each Fix Stages a Metadata Sidecar Checked Against Its Descriptor, and the Default Configuration Sections Merge One per Module](./CEF-004-module-sidecar-agreement-check-and-default-configuration-merge.md) (the stage targets and the in-place refresh), [CEF-005: The Agent-Automation Module: Absent from the Owner's Play Profile, Released Only as a Separate Developer Package](./CEF-005-agent-automation-module-separate-developer-package.md) (item 6's release cross-checks) and [CEF-007: The Test Harness Installs Nothing, It Applies Manager Profiles](./CEF-007-harness-applies-manager-profiles-and-installs-nothing.md).

## Metadata

- **Owner**: Project maintainer
- **Approved By**: Matt Modene (the maintainer), 2026-12-13

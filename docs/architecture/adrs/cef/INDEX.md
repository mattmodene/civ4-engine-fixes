# CEF Decisions Index

**Purpose**: civ4-engine-fixes' project-wide architecture decisions, the `CEF` scope prefix; also the home of the citing convention and the evidence labels that the `FIX` folder shares
**Last Updated**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Overview

`CEF` holds the decisions that govern the whole project: packaging, module classification, the adapter layout, the per-module metadata sidecar with the merge of default configuration sections, the frame of the agent-automation module, the test stage kind, and the test harness as a client of the manager's profiles. Decisions about an individual fix are in the [fix/](../fix/INDEX.md) folder, under the `FIX` prefix. Numbering is per prefix, 3-digit and sequential, and a number is never reused (ARCH-001-F). This index is the authority on the records in this folder and on each record's status; derive the next free number from the files, not from this text:

    ls CEF-*.md | sed 's/CEF-0*\([0-9]*\)-.*/\1/' | sort -n | tail -1

All seven records are **Accepted**. A record states the current decision; items are numbered in document order with no gaps, so code, tests and other records can cite one ("CEF-005 item 15"). CEF-005's feature records are the `AUT` prefix ([AUT index](../aut/INDEX.md)).

## Citing the loader's records

Records of the civ4-mod-loader repository (prefixes `CML`, `HOST`, `SDK` and `HOOK`) are cited in the cross-repository form `ID in civ4-mod-loader`, for example "SDK-001 in civ4-mod-loader". A bare identifier is never written for them: the prefixes of the two repositories are registered separately, and a bare identifier would read as a record of this repository. The loader's own ADR index is the authority for them. **Those records are not reachable from this repository**: neither repository has a published remote yet, and a path into the other repository would assume a checkout a clone does not have. So a record here cites a loader record by identifier only, never by path or link, and summarises what it relies on from it, so that it reads correctly without the loader's records. Each record's References section says so. When the loader's repository is published, the pointer to it is added here, in one place.

Within this repository, a record links another record of this repository, in either prefix folder, as a link titled `PREFIX-NNN: Exact Title` to the record's relative path at its first mention and in References; later mentions give the identifier in parentheses after a name. Where the multiplayer and state policy, the loader-lock rules or the hashed-signature form appear in a record here, they are summaries of the loader's records, which own them.

## Evidence Labels

A fact in a record carries the kind of evidence behind it:

- `[binary]`: read from the game executable (or a mod DLL) under the maintainer's Civilization IV permission.
- `[source]`: read from a mod's published source code (read, never copied).
- `[relayed]`: reported by someone else and not re-checked here.
- `[observed]`: seen directly in a run of the game or a test, without reading code: in a collected log, or on screen by the maintainer.
- `[inferred]`: reasoned from the facts beside it; not tested.
- `[gap]`: not known.

A label may name its source after a colon: `[binary: GOG exe]` (read from the GOG build, not the Steam one), `[observed: run log]` (a line in a collected spike log of the loader), `[observed: owner]` (seen by the maintainer at the screen, not in any log). A fact read from a binary is never labelled as published.

Where a record writes "evidence: binary" in prose, it means the same as `[binary]`.

## Files in This Directory

- **[CEF-001-one-dll-per-fix-against-vendored-sdk.md](./CEF-001-one-dll-per-fix-against-vendored-sdk.md)** - Accepted (2026-12-02). One DLL per fix or adapter, built against a vendored, hash-verified loader SDK header and the loader's build kit (item 6: the kit version from `tools/build-kit.txt`, the pin header and roles, the loader's pin verifier and the sidecar tooling); a fix switched off is not loaded, and an enabled fix's `DllMain` is inert (item 4); a module's name is its DLL's file stem (item 7); the one-DLL rule does not cover the automation module (item 8). Performance modules belong to the civ4-optimizations repository; this repository keeps bug fixes and feature enhancements
- **[CEF-002-module-state-classification-and-multiplayer-policy.md](./CEF-002-module-state-classification-and-multiplayer-policy.md)** - Accepted (2026-12-02). Every module is classified by the loader's `effect` and `state` fields, with its reason; the loader's policy applies, and a `gamestate` module declares the `session-gate` need
- **[CEF-003-adapter-layout-and-identity.md](./CEF-003-adapter-layout-and-identity.md)** - Accepted (2026-12-02). Per-mod adapters under `adapters/<mod>/`, gated by an identity set with the build's layout facts (the stock adapter), a verified scan (no adapter here uses it; only for a mod DLL that ships no PDB) or a verified plan over PDB-located sites (the C2C adapter); no run-time fallback between locators; per-mod authorisation and disable-on-mismatch
- **[CEF-004-module-sidecar-agreement-check-and-default-configuration-merge.md](./CEF-004-module-sidecar-agreement-check-and-default-configuration-merge.md)** - Accepted (2026-12-04). Each module stages a `<stem>.module.ini` sidecar (format: SDK-004 in civ4-mod-loader) that `make check-sidecars` proves agrees with the descriptor (the check, the descriptor read-back and the corpus runner are the loader's build kit's, vendored); the default sections merge one per module with no key-level merge; one stage target per kind, each refreshing a fixed stage path in place, the for-play stage by `make stage-play` (HOST-007 in civ4-mod-loader)
- **[CEF-005-agent-automation-module-separate-developer-package.md](./CEF-005-agent-automation-module-separate-developer-package.md)** - Accepted (2026-12-07). The agent-automation module: no default profile lists it, one DLL with no options, released only as a separate developer package; the marker and separation gates; the owner's rulings on starting a run, the clean quit, the hung-quit escalation and the saves; the exe-interface call rule; the command channel through AgentRepl; one installer, with the module present only while a developer or test profile lists it and consent given at apply time (items 27 to 35); and the rendered whole-map capture (items 38 to 40)
- **[CEF-006-test-artefacts-are-test-kind-stages.md](./CEF-006-test-artefacts-are-test-kind-stages.md)** - Accepted (2026-12-13). The test build (oracle, probe, fill trace) is built into `build/test/` and staged only as a `kind=test` stage by `make stage-test`; only a `purpose=test` profile may reference one, and such a profile may also list a for-play stage, so a run can exercise the release bytes (item 4); `check-test-stage`; the release guarantee (no test-marked byte in a for-play or developer stage or a release archive) in four layers, and a play apply replaces every test file
- **[CEF-007-harness-applies-manager-profiles-and-installs-nothing.md](./CEF-007-harness-applies-manager-profiles-and-installs-nothing.md)** - Accepted (2026-12-13). The test harness installs nothing: it applies a named test profile through civ4ml-manager (dry run, then confirmed apply), launches through the guarded path, collects logs and re-applies the previous profile, refusing while a backup of the game settings file or of the saves waits to be put back; the standing-approval conditions and where each is held; run-scoped artefacts stay under run ledgers

## Related

- [ADRs index](../INDEX.md) - Every scope folder
- [FIX index](../fix/INDEX.md) - Decisions about individual fixes
- [AUT index](../aut/INDEX.md) - The automation module's feature decisions

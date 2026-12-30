# FIX Decisions Index

**Purpose**: civ4-engine-fixes' decisions about individual fixes, the `FIX` scope prefix
**Last Updated**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Overview

The `FIX` records decide what one fix does and how it is delivered: the minimap replacement, latitude delivery and the pak memory-mapping key. Numbering is per prefix, 3-digit and sequential, and a number is never reused (ARCH-001-F). This index is the authority on the records in this folder and on each record's status; derive the next free number from the files, not from this text:

    ls FIX-*.md | sed 's/FIX-0*\([0-9]*\)-.*/\1/' | sort -n | tail -1

FIX-001, FIX-002 and FIX-004 are **Accepted**. FIX-003, the deferral of the pak memory-mapping lever, is **Superseded** by FIX-004. A record states the current decision; items are numbered in document order with no gaps, so code, tests and other records can cite one, and FIX-001 keeps an obligation ledger whose row numbers are cited elsewhere. The link form, the way the loader's records are cited, and the evidence labels are shared with the `CEF` prefix and live in the [CEF index](../cef/INDEX.md): see its [Citing the loader's records](../cef/INDEX.md#citing-the-loaders-records) and [Evidence Labels](../cef/INDEX.md#evidence-labels).

## Files in This Directory

- **[FIX-001-minimap-replacement-whole-grid-view.md](./FIX-001-minimap-replacement-whole-grid-view.md)** - Accepted (2026-12-02). Suppress the engine's whole-map minimap build and draw our own whole-grid view at true aspect, for any large or tall map under any mod; the image reproduces the engine's sun lightmap with our own maths (scale-only recorded as not chosen), 5.4 to 6.1 times faster than stock; a direct-create route, optional window groups, a test-build oracle and Steam probe, staged only as a `kind=test` stage (CEF-006); the valued capability `map-rows/1`; run in game on Steam and GOG `[observed: owner, reported 2026-12-29]` (the form that writes the scale value through the loader ran on GOG on 2026-12-29, ledger row 27); carries the overlay-alignment test and an obligation ledger (the individual instrumented checks are recorded on Steam only unless a row names GOG; `map-rows/1` in game is pending (row 26)); row 15 (the shade flag on the direct full-rebuild callers) met on Steam, row 24 (device reset) met by owner ruling with a `[gap]` finding, and the scale write through the loader smoke tested on Steam (row 27)
- **[FIX-002-latitude-delivery.md](./FIX-002-latitude-delivery.md)** - Accepted (2026-12-02). Latitude delivered as a loader-injected fix: a mod-agnostic core in `lib/latitude/` and one thin adapter DLL per game DLL (the C2C adapter locates its site and row member through the user's PDB map and verifies one hashed window, so a C2C user without the PDB does not get the fix; the stock adapter has an identity set); run in game on Steam and GOG `[observed: owner, reported 2026-12-29]`; the current PDB-located Caveman2Cosmos form ran on GOG on 2026-12-29; no upstream pull request, no save field, no source patch; carries the in-game verification ledger (gaps: the scenario start path, the capability's withdrawal during play, the C2C adapter's climate parity and the stand-down paths other than `no-pdb-map`)
- **[FIX-003-pak-memory-mapping-lever-deferred.md](./FIX-003-pak-memory-mapping-lever-deferred.md)** - Superseded (2026-12-28) by FIX-004. It deferred any patch of the pak memory-mapping code until the cause of the ini flag's non-effect was known
- **[FIX-004-pak-mapping-key-honoured-at-the-catalog-call.md](./FIX-004-pak-mapping-key-honoured-at-the-catalog-call.md)** - Accepted (2026-12-28); supersedes FIX-003. The cause (the engine maps the archives before it looks the key up) and a module that acts at the file catalog call with the engine's own lookups, so that `DisablePAKMemoryMapping` takes effect as written. Its game-data writes go through the loader's data-write functions; `presentation`, `state = none`; off unless the ini key says so. The release module passed its live check on Steam on 2026-12-28 and ran on GOG on 2026-12-29; a long session is open

## Related

- [ADRs index](../INDEX.md) - Every scope folder
- [CEF index](../cef/INDEX.md) - Project-wide decisions, the citing convention and the evidence labels

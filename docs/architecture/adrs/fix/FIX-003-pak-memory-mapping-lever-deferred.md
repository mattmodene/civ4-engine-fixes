# FIX-003: The Pak Memory-Mapping Lever Is Deferred Until the Root Cause Is Known

**Status**: Superseded
**Date**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))
**Superseded by**: FIX-004

This record is history. The rule in force is [FIX-004: The Pak Memory-Mapping Key Is Honoured by Acting at the Engine's File Catalog Call](./FIX-004-pak-mapping-key-honoured-at-the-catalog-call.md).

## Context

The game is a 32-bit process and memory-maps its art archives: about 1.2 GB of address space in six file-backed `.FPK` views (from the process's own mapping table, on the maintainer's test setup under Proton). On giant late-game maps the process runs out of address space. The engine has a `DisablePAKMemoryMapping` key under `[CONFIG]` in `CivilizationIV.ini`, but setting it to 1 did not remove the mappings, and the cause was not known. Two launch options had recovered about 900 MB on the same setup; they are launch settings, not a fix of this repository.

## Decision

We deferred any pak memory-mapping fix until the cause of the key's non-effect was established.

1. First establish why the six archives stay mapped.
2. Only then choose among a configuration instruction, a patch of the flag, or a hook at the open path.
3. If the cause is an ordering issue, the fix may have to act at the loader's earliest safe point.
4. Any module that results is classified when it is written ([CEF-002](../cef/CEF-002-module-state-classification-and-multiplayer-policy.md)).
5. This record is revised when the cause is known, or superseded if the lever is dropped.

Before any patch, the six views were to be shown gone from the mapping table with the lever applied, and a long session and a large map load shown to behave correctly. FIX-004 carries what is still open of this.

## Consequences

No module that might do nothing was shipped. Large-map users kept the address-space pressure until the cause was found.

## Alternatives Considered

1. **Ship a patch that forces the flag at once.** It set the same byte as the ini key, which had not worked.
2. **Drop the idea.** It gave up a large gain while the engine plainly had a working flag.
3. **Rely on the launch options alone.** Not enough for the largest maps.

## References

- [FIX-004](./FIX-004-pak-mapping-key-honoured-at-the-catalog-call.md), which supersedes this record.
- [Findings note](../../../pak-mapping-trace-findings.md) and [trace plan](../../../pak-mapping-trace-plan.md).

## Amendments

### 2026-12-28: Superseded by FIX-004

**Superseded By**: [FIX-004: The Pak Memory-Mapping Key Is Honoured by Acting at the Engine's File Catalog Call](./FIX-004-pak-mapping-key-honoured-at-the-catalog-call.md).

**Reason.** The cause is known and the module is decided: the engine maps the archives before it looks the key up, and a module acts at the file catalog call.

## Metadata

- **Owner**: Project maintainer
- **Approved By**: Matt Modene (the maintainer), 2026-12-02

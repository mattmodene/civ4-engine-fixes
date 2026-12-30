# Architecture Decision Records Index

**Purpose**: civ4-engine-fixes' ADRs, one folder per scope prefix
**Last Updated**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Overview

Every ADR lives in the folder named by its scope prefix in lowercase (ARCH-001, Scope Prefixes). The three prefixes (`CEF`, `FIX` and `AUT`) are each registered in this repository's prefix registry, [PREFIXES.md](../../PREFIXES.md). The records cite records of the separate civ4-mod-loader repository, which is not reachable from this one; the [CEF index](./cef/INDEX.md#citing-the-loaders-records) says how they are cited.

A record's **Date** is the date its current wording was settled, so a record rewritten in place carries the date of the rewrite.

**A record is written as built.** When a later decision changes a rule, the rule is rewritten in the record it changes as though it had always read that way; a record carries no `## Amendments` section, no dated amendment notes and no "previously" prose. Pitfalls, rejected alternatives, negative results and measured figures stay, because they are the reason a rule reads as it does. Item numbers and ledger row numbers are not renumbered, because other records, code and tests cite them.

**Owner-decided deviation from ARCH-001-E and ARCH-001-G (2026-12-29).** The standard requires a dated `## Amendments` entry for every change to an Accepted record. This repository does not keep them: the owner decided that amendments are folded into the original design, and that an amendment is kept only where it shows a common pitfall the work had to get around (written into the body where it reads better there). An audit against ARCH-001-E and ARCH-001-G reads this point as non-conformant by design. Two records keep what something else needs: FIX-003, a superseded record, keeps the dated entry that records its supersession; and AUT-006 keeps two dated headings with their status lines inside its Decision, because `harness/replay_digest.py` reads them before it compares anything.

This index is in the categories-only form (DOCS-002 §3.5): it lists each prefix folder once and nothing from below it, and each folder's own index lists its decisions.

## Subdirectories

### [cef/](./cef/)
The project-wide decisions, the `CEF` scope prefix: packaging, module classification, the adapter layout, the module metadata sidecar with the default-configuration merge (CEF-004), the frame of the agent-automation module, listed by no default profile and released only as a separate developer package (CEF-005), the test stage kind (CEF-006) and the test harness as a client of the manager's profiles (CEF-007). It also holds the citing convention for the loader's records.

**Contains**: 7 ADRs

**View details**: See [cef/INDEX.md](./cef/INDEX.md)

### [fix/](./fix/)
The decisions about individual fixes, the `FIX` scope prefix: the minimap replacement, latitude delivery, the pak memory-mapping fix and the superseded deferral before it.

**Contains**: 4 ADRs

**View details**: See [fix/INDEX.md](./fix/INDEX.md)

### [aut/](./aut/)
The decisions about the features of the agent-automation module, the `AUT` scope prefix. AUT-001 (the menu console pump), AUT-002 (loading a named save), AUT-003 (the unattended new game), AUT-004 (the run lifecycle) AUT-005 (the whole-map dump, render and diff) and AUT-006 (the deterministic two-run replay) are all Accepted. The rendered whole-map capture is items 38 to 40 of CEF-005, not an `AUT` record.

**Contains**: the `AUT` records, listed in [the AUT index](./aut/INDEX.md)

**View details**: See [aut/INDEX.md](./aut/INDEX.md)

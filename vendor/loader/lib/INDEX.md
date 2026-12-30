# vendor/loader/lib Index

**Purpose**: The loader's fix kit and signature-table library (CML-005 items 1 and 7), byte-identical at the pinned commit. Module sources include them by their vendored path (`vendor/loader/lib/fixkit/text.h`). Lists direct children only.
**Last Updated**: 2026-12-20
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Subdirectories

### [fixkit/](./fixkit/INDEX.md)
Code every fix module needs: the log-line builder, the all-or-nothing self-disable, the engine-call and register-call helpers, the PE `.text` finder, the window scan, the mod gate and the DLL entry point.

**View details**: See [fixkit/INDEX.md](./fixkit/INDEX.md)

### [sigtable/](./sigtable/INDEX.md)
The compile-in table of hashed signature windows (header) and its lookup.

**View details**: See [sigtable/INDEX.md](./sigtable/INDEX.md)

### [maptable/](./maptable/INDEX.md)
The generic half of a per-plot table rebuilt on the loader's map events (CML-006; header-only, allocation-free).

**View details**: See [maptable/INDEX.md](./maptable/INDEX.md)

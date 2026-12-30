# modules/pak-mapping/core Index

**Purpose**: The portable core of the pak-mapping module: no platform header, no allocation, restricted subset; tested natively in [tests/pak-mapping/](../../../tests/pak-mapping/INDEX.md). Lists direct children only.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[pak_mapping.h](./pak_mapping.h)**, **[pak_mapping.cpp](./pak_mapping.cpp)** - The window names and offsets, `register_patch` (every window verified, the two flag addresses equal and the flag byte claimed, or no patch), `on_catalog_call` (the probe, the lookups, the restore and the flag write, all writes through `data_write`) and the `catalog-call:` line

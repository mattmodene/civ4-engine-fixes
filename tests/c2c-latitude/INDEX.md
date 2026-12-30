# tests/c2c-latitude Index

**Purpose**: Native tests of the C2C latitude adapter's data (`adapters/c2c/latitude/builds.*`) and its module. Lists direct children only.
**Last Updated**: 2026-12-22
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[test_module.cpp](./test_module.cpp)** - The adapter's module against a fake loader: the descriptor (pdb-map, session-gate and mod-adapter needs, no scope, ABI as declared), the request list against the names asked for, the one PDB-symbol detour with its window at the symbol, any identity attempted and logged `coverage=read` or `unread`, each stand-down of the verified plan and the other disable paths (each places nothing and announces nothing; the capability is announced only at `gamedll-ready`), the row read at the mapped offset, and the gate's verdict followed through the detour's replacement (active: the band; inert: every row to the original)
- **[test_builds.cpp](./test_builds.cpp)** - GUID text read into the stored bytes (independent expected values) and the read-build lookup by GUID and age together

## Related

- [Parent: tests](../INDEX.md)

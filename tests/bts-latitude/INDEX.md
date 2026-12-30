# tests/bts-latitude Index

**Purpose**: Native tests of the stock BTS latitude adapter (`adapters/bts/latitude/`). Lists direct children only.
**Last Updated**: 2026-12-22
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[test_builds.cpp](./test_builds.cpp)** - The identity set from the table, the two stock builds, and the cross-test that no stock GUID is a build the C2C adapter's pair was read on (it has no identity set since 2026-12-08)
- **[test_module.cpp](./test_module.cpp)** - The module through the fake loader: identity, bridge (each missing bridge function in turn) and detour refusals, and the replacement's row read and stock formula

## Related

- [Parent: tests](../INDEX.md)

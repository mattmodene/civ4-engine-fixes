# adapters/bts/latitude Index

**Purpose**: The stock Beyond the Sword latitude adapter (FIX-002, CEF-003): `build/bts-latitude.dll`. Lists direct children only.
**Last Updated**: 2026-12-22
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[README.md](./README.md)** - What it does, its identity set, its window, its authorisation, its evidence labels
- **[bts-latitude.module.ini](./bts-latitude.module.ini)** - The adapter's metadata sidecar (SDK-004, CEF-004): its descriptor and the two stock identities (the `mod` value is provisional, see its header), checked by `make check-sidecars` and staged by `make stage-play`
- **[AUTHORISATION.md](./AUTHORISATION.md)** - The maintainer's authorisation for the DLL work and its date, what was read from the binary and how it is labelled, the hashed windows, and that no bytes are committed
- **[module.cpp](./module.cpp)** / **[replacement.h](./replacement.h)** - The four exports, the descriptor, the one window detour and the replacement
- **[builds.h](./builds.h)** / **[builds.cpp](./builds.cpp)** / **[builds_table.inc](./builds_table.inc)** - The supported builds (identity, window label, row offset), the identity set made from them (the GUID-text reader and the compare are `lib/identity`'s)
- **[module.mk](./module.mk)** - The DLL and the native tests
- **[bts-latitude.ini](./bts-latitude.ini)** - The default configuration section (`make stage-play` merges it into the staged civ4ml.ini)

## Related

- [FIX-002](../../../docs/architecture/adrs/fix/FIX-002-latitude-delivery.md)
- [Stock read](../../../docs/latitude-stock-bts.md)
- [Parent: adapters/bts](../INDEX.md)

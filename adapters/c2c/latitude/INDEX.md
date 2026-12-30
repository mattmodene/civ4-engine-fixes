# adapters/c2c/latitude Index

**Purpose**: The Caveman2Cosmos latitude adapter (FIX-002, CEF-003): `build/c2c-latitude.dll`. Lists direct children only.
**Last Updated**: 2026-12-22
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[README.md](./README.md)** - What it does, how it is located through the user's PDB map (no identity set; no mod scope declared to the loader, it runs only on the mods its `mods` list names), when it stands down, its authorisation
- **[c2c-latitude.module.ini](./c2c-latitude.module.ini)** - The adapter's metadata sidecar (SDK-004, CEF-004): its descriptor (needs `pdb-map` and `mod-adapter`, no identity section), checked by `make check-sidecars` and staged by `make stage-play`
- **[AUTHORISATION.md](./AUTHORISATION.md)** - The maintainer's authorisation for the DLL work and its date, what was read from the binary and how it is labelled, the hashed windows, and that no bytes are committed
- **[module.cpp](./module.cpp)** - The four exports, the descriptor, the verified plan and the one PDB-symbol detour
- **[builds.h](./builds.h)** / **[builds.cpp](./builds.cpp)** - The read builds for the `coverage=` log line (never a gate), the GUID-text reader
- **[module.mk](./module.mk)** - The DLL and the native tests of the module and the read-build data
- **[c2c-latitude.pdb-requests.txt](./c2c-latitude.pdb-requests.txt)** - The names looked up in the user's PDB map (the function and the row member), staged as `tools/pdb-requests/c2c-latitude.txt`
- **[c2c-latitude.ini](./c2c-latitude.ini)** - The default configuration section (`make stage-play` merges it into the staged civ4ml.ini)

## Related

- [FIX-002](../../../docs/architecture/adrs/fix/FIX-002-latitude-delivery.md)
- [Coverage read](../../../docs/latitude-coverage-c2c.md)
- [Parent: adapters/c2c](../INDEX.md)

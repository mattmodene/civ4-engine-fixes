# modules/pak-mapping Index

**Purpose**: The pak-mapping fix module ([FIX-004](../../docs/architecture/adrs/fix/FIX-004-pak-mapping-key-honoured-at-the-catalog-call.md)), for the Steam and GOG builds. Lists direct children only.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[README.md](./README.md)** - What the module does, what it writes and what it logs
- **[module.cpp](./module.cpp)** - The loader entry points, the function the stub calls and the loader calls behind the core's port
- **[stub.h](./stub.h)**, **[stub.cpp](./stub.cpp)** - The patched call's target and the two thunks for the engine's ini lookups, in assembly
- **[module.mk](./module.mk)** - The DLL, the native tests, `test-pak-mapping-wine` and `selftest-pak-mapping`
- **[pak-mapping.ini](./pak-mapping.ini)** - The default configuration section
- **[pak-mapping.module.ini](./pak-mapping.module.ini)** - The module metadata sidecar

## Subdirectories

### [core/](./core/INDEX.md)
The portable logic: site resolution, what the patched call does and its log line.

**View details**: See [core/INDEX.md](./core/INDEX.md)

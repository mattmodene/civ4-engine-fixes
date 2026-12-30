# vendor/loader Index

**Purpose**: civ4-mod-loader's build kit (CML-005; the list is `tools/build-kit.txt`) vendored here at its loader-relative paths, never edited here (CEF-001 items 3 and 6). Lists direct children only.
**Last Updated**: 2026-12-18
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[pins.txt](./pins.txt)** - The pin record: the loader's base commit and tag, the kit version, and the SHA-256 of every vendored file (these, with a role of `kit`, `loader-windows` or `extra`, and the loader's windows under `signatures/loader/`), each marked byte-identical to the commit or taken from the loader's work tree. `tools/check-vendor.py` (the kit's own pin verifier) recomputes every hash; a changed file, a missing file, an unrecorded file and a kit line the kit version does not list fail the build
- **[toolchain.lock](./toolchain.lock)** - The pinned llvm-mingw release (version, URL, sha256), read by `tools/toolchain.sh`

## Subdirectories

### [lib/](./lib/INDEX.md)
The fix kit (`fixkit/`) and the signature-table lookup (`sigtable/`).

**View details**: See [lib/INDEX.md](./lib/INDEX.md)

### [mk/](./mk/INDEX.md)
The build macros (`common.mk`, `native-test-core.mk`) and the fix kit and signature-table fragments.

**View details**: See [mk/INDEX.md](./mk/INDEX.md)

### [sdk/](./sdk/INDEX.md)
The module SDK headers (`civml_sdk.h`, `civml_thiscall.h`, `civml_hotpath.h`, `civml_field.h`).

**View details**: See [sdk/INDEX.md](./sdk/INDEX.md)

### [support/](./support/INDEX.md)
`minicrt.cpp`: the four memory routines every CRT-free DLL links.

**View details**: See [support/INDEX.md](./support/INDEX.md)

### [tests/](./tests/INDEX.md)
The selftest coverage of the gates (fixtures and the gate tests), the native test kit and the export-table check.

**View details**: See [tests/INDEX.md](./tests/INDEX.md)

### [tools/](./tools/INDEX.md)
The loader's gate, build, signature and staging tools, the kit list and the pin verifier that this repository vendors.

**View details**: See [tools/INDEX.md](./tools/INDEX.md)

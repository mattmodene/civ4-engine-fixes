# lib Index

**Purpose**: Code shared by the fix modules that is this repository's own, built as a target-flavor library with the vendored `add_target_lib` macro and linked by naming it in the `ARCHIVES` argument of `add_dll`. The fix kit and the signature-table lookup are the loader's build kit, vendored under `../vendor/loader/lib/` (CML-005). Lists direct children only.
**Last Updated**: 2026-12-22
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Subdirectories

### [identity/](./identity/INDEX.md)
The CodeView identity of a game DLL build (GUID and age) as the latitude adapters use it: the text reader and the compare. Header only.

**View details**: See [identity/INDEX.md](./identity/INDEX.md)

### [latitude/](./latitude/INDEX.md)
The mod-agnostic core of the latitude fix (FIX-002): row validation, band mapping for both formula kinds, the per-map cache and its triggers, the Python-bridge read and the capability announcement.

**View details**: See [latitude/INDEX.md](./latitude/INDEX.md)

### [pdbgate/](./pdbgate/INDEX.md)
The verified plan of a PDB-located adapter (CEF-003): the field bind at a declared type, the verify of a PDB-symbol site and the stand-down reasons. Header only.

**View details**: See [pdbgate/INDEX.md](./pdbgate/INDEX.md)

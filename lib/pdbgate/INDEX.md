# lib/pdbgate Index

**Purpose**: The verified plan of a PDB-located adapter (CEF-003): shared by every adapter whose sites and fields come from the user's PDB map. Header only, restricted subset. It names no mod, symbol or number. Lists direct children only.
**Last Updated**: 2026-12-22
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[pdbgate.h](./pdbgate.h)** - The ABI a PDB-located adapter declares (1.6, the minor of `field_info`), the field bind at a declared width and signedness (`field_info`), the read-only verify of a PDB-symbol site, and the stand-down with its reasons (`no-pdb-map`, `symbol-not-found`, `offset-miss`, `type-mismatch`), each line carrying `notice=fix-not-applied`

## Related

- [Parent: lib](../INDEX.md)

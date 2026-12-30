# vendor/loader/lib/sigtable Index

**Purpose**: The compile-in signature table's header and lookup (kit role `signature-tool`), byte-identical at the pinned commit; the table itself is generated per image set by the vendored `tools/gen-sigtable.py` (`mk/sigtable.mk`). Lists direct children only.
**Last Updated**: 2026-12-18
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[sigtable.h](./sigtable.h)** - `CivmlSigEntry`, `civml_sig_table`, `civml_sig_table_count` and `civml_sig_find`
- **[sigtable.cpp](./sigtable.cpp)** - The lookup (whole-string compare of build label and window name)

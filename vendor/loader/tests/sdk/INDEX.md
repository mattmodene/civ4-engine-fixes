# vendor/loader/tests/sdk Index

**Purpose**: The loader's export-table check, byte-identical to the loader's file at the pinned commit (CEF-001 item 6, amendment 2026-12-01). Lists direct children only.
**Last Updated**: 2026-12-01
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[check_exports.py](./check_exports.py)** - Reads a built DLL's export table with `tools/pereader.py` and fails unless it is exactly the four undecorated module exports of SDK-001 11.3 (`module_describe`, `module_init`, `module_on_phase`, `module_shutdown`)

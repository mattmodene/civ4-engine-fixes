# vendor/loader/tests Index

**Purpose**: civ4-mod-loader's test files vendored here at their loader-relative paths, never edited here (CEF-001 item 6, amendment 2026-12-01 "subset gates"). Lists direct children only.
**Last Updated**: 2026-12-01
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Subdirectories

### [gates/](./gates/INDEX.md)
The fixtures of `check-no-ctors` and `check-no-stl`.

**View details**: See [gates/INDEX.md](./gates/INDEX.md)

### [native/](./native/INDEX.md)
`testkit.h`, the in-house native test runner.

**View details**: See [native/INDEX.md](./native/INDEX.md)

### [sdk/](./sdk/INDEX.md)
`check_exports.py`, the export-table check of a built module DLL.

**View details**: See [sdk/INDEX.md](./sdk/INDEX.md)

### [tools/](./tools/INDEX.md)
`test_check_no_stl.py`, the test of the `check-no-stl` gate.

**View details**: See [tools/INDEX.md](./tools/INDEX.md)

### fixtures/sidecar-corpus/ (no index of its own)
The loader's module-sidecar conformance corpus (`cases/`, `CASES.md`, `README.md`, `LICENSE`, `PIN.txt`), vendored byte for byte with role `extra`; it carries no `INDEX.md` because its own `PIN.txt` hashes every file in the folder. Run by `make test-sidecar-corpus` (the kit's `tests/tools/test_sidecar_corpus.py`).

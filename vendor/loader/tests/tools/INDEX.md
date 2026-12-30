# vendor/loader/tests/tools Index

**Purpose**: The loader's tests of its gates (kit role `gate-fixture`), byte-identical to the loader's files at the pinned commit (CEF-001 item 6; CML-005). Lists direct children only. Only `test_check_no_stl.py` (through `selftest-gates`) and `test_check_signatures.py` (through `selftest-signatures`, on a scratch copy) run here; `test_check_nobytes.py` and `test_check_imports.py` are the loader's own copies, and this repository's no-bytes test is `tests/tools/test_check_nobytes.py`.
**Last Updated**: 2026-12-20
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[test_check_no_stl.py](./test_check_no_stl.py)** - Proves `tools/check-no-stl.py` rejects containers, strings, iostreams, thread and C runtime headers, a wrapper header the standard does not list and a `std::` name outside the allowed three, on synthetic sources, and accepts the controls; run through `make selftest-gates` as `python3 -I -B`
- **[test_check_signatures.py](./test_check_signatures.py)** - One negative control per signature rule on synthetic windows (kit fixture; run on a scratch copy by `make selftest-signatures`)
- **[test_check_nobytes.py](./test_check_nobytes.py)** - The loader's own negative controls of the no-bytes gate (vendored with the kit; not run here)
- **[test_check_imports.py](./test_check_imports.py)** - The loader's own negative controls of the import gate (vendored with the kit; not run here)
- **[test_check_sidecars.py](./test_check_sidecars.py)** - The kit's self-test of the sidecar check over a synthetic tree (`make selftest-sidecars`; run from the vendored files)
- **[test_check_option_reads.py](./test_check_option_reads.py)** - The kit's self-test of the option-reads check over fake recorders (`make selftest-option-reads`; run from the vendored files)
- **[test_sidecar_corpus.py](./test_sidecar_corpus.py)** - The kit's reader over the sidecar corpus, compared with each `.expect` (`make test-sidecar-corpus`)
- **[sidecar-corpus-findings.txt](./sidecar-corpus-findings.txt)** - The exact list of corpus cases on which the kit's reader disagrees; the loader's file
- **[test_check_memory.py](./test_check_memory.py)** - The kit's own negative controls of the memory-budget gate over synthetic PE files (`make selftest-memory`)

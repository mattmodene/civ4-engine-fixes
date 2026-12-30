# tests/pak-mapping Index

**Purpose**: Tests of the pak-mapping module ([modules/pak-mapping/](../../modules/pak-mapping/INDEX.md)). Lists direct children only.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[test_pak_mapping.cpp](./test_pak_mapping.cpp)** - Native: what the patched call does, with each write and each refusal of one, the log line, and site resolution for both builds with each window altered or missing and the claim refused
- **[test_module.cpp](./test_module.cpp)** - Native: the entry points against a fake loader and exe with the real compiled-in table, the written pages read-only but for the fake `data_write`
- **[test_stub_win.cpp](./test_stub_win.cpp)** - 32-bit, under Wine: the stub and thunks run for real against fakes
- **[run-stub-test.sh](./run-stub-test.sh)** - `make test-pak-mapping-wine`: the run and its planted faults
- **[run-restore-control.sh](./run-restore-control.sh)** - `make selftest-pak-mapping`: a core without the restoring write must fail

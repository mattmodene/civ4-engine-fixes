# tests Index

**Purpose**: Tests of civ4-engine-fixes: of the tools and gates, the module code, and the signature table. The gate fixtures are the loader's, vendored under `vendor/loader/tests/gates/`. Lists direct children only.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[gates_oracle_fixture.cpp](./gates_oracle_fixture.cpp)** - The DLL fixture of the oracle gate's self-test (`make selftest-oracle-gate`): built with `-DCIV4CEF_TEST_BUILD=1` it holds the test-build oracle's code and strings and the gate must fail it; built without, the gate must pass it. Not part of the product and never in `DLLS`

## Subdirectories

### [tools/](./tools/INDEX.md)
Tests of the Python tools in `tools/` and of the vendored gate.

**View details**: See [tools/INDEX.md](./tools/INDEX.md)

### [harness/](./harness/INDEX.md)
pytest tests of the agent test harness in `harness/` (`make test-harness`), which run on a fake process table and a fake civ4ml-manager.

**View details**: See [harness/INDEX.md](./harness/INDEX.md)

### [minimap/](./minimap/INDEX.md)
Native tests of the minimap module: the size policy, the lightmap core and cache, the engine-input reading, the shell and the exports.

**View details**: See [minimap/INDEX.md](./minimap/INDEX.md)

### [reset-trace/](./reset-trace/INDEX.md)
Native tests of the reset-trace test module: the line formats and the locate-and-register logic (table, scan, refusals), and the entry points against a fake loader.

**View details**: See [reset-trace/INDEX.md](./reset-trace/INDEX.md)

### [c2c-latitude/](./c2c-latitude/INDEX.md)
Native tests of the C2C latitude adapter's identity data and row read.

**View details**: See [c2c-latitude/INDEX.md](./c2c-latitude/INDEX.md)

### [automation/](./automation/INDEX.md)
Native tests of the agent-automation module: the menu pump against a fake port, and the entry points against a fake loader.

**View details**: See [automation/INDEX.md](./automation/INDEX.md)

### [bts-latitude/](./bts-latitude/INDEX.md)
Native tests of the stock BTS latitude adapter: identity data and the module.

**View details**: See [bts-latitude/INDEX.md](./bts-latitude/INDEX.md)

### [identity/](./identity/INDEX.md)
Native tests of `lib/identity`: the GUID-text reader and the compare.

**View details**: See [identity/INDEX.md](./identity/INDEX.md)

### [latitude/](./latitude/INDEX.md)
Native tests of `lib/latitude`: the band mapping against an independent oracle, the state machine and the install path.

**View details**: See [latitude/INDEX.md](./latitude/INDEX.md)

### [loader-hosted/](./loader-hosted/INDEX.md)
The minimap module and the two latitude adapters (C2C and stock BTS) run through the loader's own module host (`make test-loader-hosted LOADER_SRC=...`, part of `make check`).

**View details**: See [loader-hosted/INDEX.md](./loader-hosted/INDEX.md)

### [pak-mapping/](./pak-mapping/INDEX.md)
Tests of the pak-mapping module: the decision, the writes, lines and site resolution, the entry points against a fake loader, and its assembly run under Wine.

**View details**: See [pak-mapping/INDEX.md](./pak-mapping/INDEX.md)

### [pak-probe/](./pak-probe/INDEX.md)
The format probe of the pak mapping trace (run by hand).

**View details**: See [pak-probe/INDEX.md](./pak-probe/INDEX.md)

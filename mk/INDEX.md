# mk Index

**Purpose**: This repository's make fragments, included by the Makefile after the loader's vendored `vendor/loader/mk/common.mk`. Lists direct children only.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[vendor.mk](./vendor.mk)** - `verify-vendor` (recompute every vendored hash with the kit's vendored pin verifier), `selftest-vendor` (the positive control of this repository's wiring) and `check-sdk-headers` (the SDK headers as C11 and C++20 with the module flags)
- **[gates.mk](./gates.mk)** - `check-imports`, `check-size`, `check-exports`, `check-no-ctors`, `check-no-stl`, `gates`, and the fixture DLLs and `selftest-gates`
- **[automation.mk](./automation.mk)** - `check-no-automation`, `check-automation-separate` and `check-automation-marker` (part of `make gates`) and `selftest-automation-gate`: keeps the agent-automation module (off by default, released only as a separate developer package) out of every default artefact and out of the default build
- **[automation-build.mk](./automation-build.mk)** - The module's build, a make of its own run by `make build-automation`: `build/automation/automation.dll` with the loader's vendored macros, and its import, size (`tools/size-budget-automation.txt`), export, constructor and marker gates
- **[automation-package.mk](./automation-package.mk)** - `build-automation`, `stage-automation`, `check-automation-package`, `check-automation-no-exit`, `check-automation`, `selftest-automation-package` and the module's native tests
- **[release.mk](./release.mk)** - `make release` (the two archives from one commit, the bundle made from `make stage-play` and the `ENGINE_FIXES_VERSION` file, cross-checked; publishes nothing) and `selftest-release` (part of `make selftest-automation-gate`)
- **[oracle.mk](./oracle.mk)** - `check-no-oracle` (part of `make gates`) and `selftest-oracle-gate`: keeps the test-build-only oracle out of every release, with a deliberately oracle-bearing DLL as the positive control; the test build itself (`make build TEST_BUILD=1`) is `build/test/` (the `BUILD` override in the Makefile)
- **[signatures.mk](./signatures.mk)** - `check-signatures` (the kit's vendored checker) and `selftest-signatures` (the kit's vendored fixture, run on a scratch copy)
- **[sigtable.mk](./sigtable.mk)** - This repository's set lines (`exe`, `c2c`, `bts`) of the kit's signature-table fragment (`vendor/loader/mk/sigtable.mk`), which generates the sources and builds the `sigtable` lookup and the `sigtable-<set>` data libraries; the `exe` set excludes the `automation-*`, `testbuild-trace-*` and `pak-mapping-*` windows; and `selftest-sigtable` (each module DLL holds the labels of its own images only)
- **[automation-sigtable.mk](./automation-sigtable.mk)** - The automation module's own table source (`build/gen/sigtable_automation.cpp`: the exe images' `automation-*` windows only), included by `sigtable.mk` and by `automation-build.mk`
- **[reset-trace-sigtable.mk](./reset-trace-sigtable.mk)** - The reset-trace test module's own table source (`build/gen/sigtable_reset_trace.cpp`: the exe images' `testbuild-trace-*` windows only, test windows included), included by `sigtable.mk`; linked only into the test build's `reset-trace.dll` (`modules/reset-trace/module.mk`)
- **[pak-mapping-sigtable.mk](./pak-mapping-sigtable.mk)** - The pak-mapping module's own table source (`build/gen/sigtable_pak_mapping.cpp`: the `pak-mapping-*` windows of both exe images), included by `sigtable.mk`; linked only into `pak-mapping.dll` (`modules/pak-mapping/module.mk`) and its tests
- **[nobytes.mk](./nobytes.mk)** - `check-nobytes`, `selftest-nobytes` and `nobytes-rules-hash`
- **[modules.mk](./modules.mk)** - Includes each `modules/<id>/module.mk` and `adapters/<mod>/<id>/module.mk`
- **[identity.mk](./identity.mk)** - The native test of the header-only `lib/identity`
- **[latitude.mk](./latitude.mk)** - The mod-agnostic `latitude` library (FIX-002), its native tests and the golden-table check
- **[py24.mk](./py24.mk)** - `make check-py24` and `make selftest-py24`: the Python 2.4 syntax lint of the game-run scripts in `tools/py24-files.txt`, with civ4-debug-tools' checker run in place (the sibling checkout, or `CIV4_PY24_CHECK`); and `make check-game-api`, which holds the game names those scripts use to a Caveman2Cosmos checkout (the two py24 targets are part of `make check`)
- **[loader-hosted.mk](./loader-hosted.mk)** - `make test-loader-hosted LOADER_SRC=<checkout>`: the minimap module, the two latitude adapters and the automation module run through the loader's own module host, compiled in place from a loader checkout (part of `make check`; `LOADER_SRC` defaults to the sibling `../civ4-mod-loader`)
- **[harness.mk](./harness.mk)** - `make test-harness`: the pytest tests of the agent test harness in `harness/` (on a fake process table and a fake civ4ml-manager), part of `make test` (pytest is a development dependency); `check-manager-contract` and `selftest-manager-contract`, which hold the harness's copy of the manager's contract fixtures equal to the manager's own
- **[overlay-test.mk](./overlay-test.mk)** - `make test-overlay`: the offline tests of the overlay-alignment analysis tool over synthetic pictures, part of `make test`
- **[stage.mk](./stage.mk)** - `make stage-play` (the for-play stage) and `make stage-test` (the kind=test stage, CEF-006), each refreshed in place, with the loader's stage checker built in place as `build/tools/stage-check`; `check-test-stage`; `refuse-test-build` (stage-play, stage-automation and release take no test build); and `selftest-stage`, `selftest-stage-play`, `selftest-stage-test` `fresh-dll` (the second build from nothing that every stage goal needs) and its control `selftest-fresh-build` are here too.
- **[sidecars.mk](./sidecars.mk)** - This repository's use of the loader's vendored sidecar tooling: sets `LOADER_INC`, `SIDECAR_MANIFEST`, `SIDECAR_PREP` and `OPTION_READS_MANIFEST` (the for-play manifest; empty, and `check-option-reads` refused, under `TEST_BUILD=1`), includes the kit's `vendor/loader/mk/sidecars.mk`, declares one `sd_module` line per module (each builds the descriptor read-back and the option recorder), and adds `selftest-sidecars-repo` and `selftest-option-reads-repo`
- **[memory.mk](./memory.mk)** - `check-memory` (the loader's vendored gate over the built module DLLs and `tools/memory-budget.txt`, the sidecars copied into `build/memory-sidecars/` first) and `selftest-memory`

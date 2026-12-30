# vendor/loader/tools Index

**Purpose**: Tools vendored from civ4-mod-loader's `tools/`, byte-identical to the loader's file at the pinned commit (CEF-001 item 6). Lists direct children only.
**Last Updated**: 2026-12-20
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[check-imports.py](./check-imports.py)** - The import allow-list gate: fails any import of a built DLL not on the allow-list, and a TLS directory or a wrong machine type
- **[check-no-ctors.py](./check-no-ctors.py)** - The never-run start-up table gate (coding standard rules 14 and 19): fails a linked object or archive member with a `.ctors`, `.dtors`, `.init_array`, `.fini_array`, `.preinit_array` or `.CRT$*` section, or a `__builtin_cpu_*` reference (CEF-001 amendment 2026-12-01, "subset gates")
- **[check-no-stl.py](./check-no-stl.py)** - The standard-library include gate (rules 5 and 6): fails an `#include <...>` outside its allow-list and a `std::` name beyond `span`, `array`, `optional`
- **[check-size.sh](./check-size.sh)** - The size-budget gate: fails a DLL over its budget or with none
- **[check-nobytes.py](./check-nobytes.py)** - The repository-wide no-bytes gate (CML-002 items 6 and 9). This repository's allow-list is `tools/nobytes-digests.txt` and its tests are `tests/tools/test_check_nobytes.py`; rules are in `docs/nobytes-gate.md`
- **[hash-signature.py](./hash-signature.py)** - Turns a local raw signature into the committed hashed form, and checks committed `.sighash` files against the window rules
- **[import-allowlist.txt](./import-allowlist.txt)** - The imports a DLL may have (Windows 10 system-DLL functions; no C runtime)
- **[lib-stage.sh](./lib-stage.sh)** - The generic half of a staging script (the target check, the manifest line checks, the copy, the `MANIFEST.sha256`), sourced by this repository's `tools/stage.sh`; it sources `lib-safepath.sh` beside it
- **[lib-stage-atomic.sh](./lib-stage-atomic.sh)** - Makes a staging script fail clean: the stage is built in a hidden sibling directory of its target and moved into place only after every check passed, so a half-written directory never looks like a usable stage (sourced by this repository's `tools/stage.sh`, for `make stage` and `make stage-play`)
- **[selftest-gates.sh](./selftest-gates.sh)** - The negative controls of the import, size, export, constructor and include gates and of the toolchain pin check, parametrised by its arguments (`mk/gates.mk` passes `--exports` and `--tc-bin`)
- **[lib-safepath.sh](./lib-safepath.sh)** - The one path guard of the staging scripts: refuses a destination that is, or sits inside, a game, Steam, Proton or Wine location, after resolving the path (sourced by this repository's `tools/stage.sh`)
- **[game_process.py](./game_process.py)** - The loader's one "is the game running" detector (Linux /proc; running, lingering, absent; fails closed; a program under a build or test output tree is not the game); `harness/common.py` imports it and re-exports `game_state`, `game_running`, `GameState` and the `STATE_*` names
- **[pereader.py](./pereader.py)** - The PE reader `check-imports.py` imports (CEF-001 amendment 2026-12-01)
- **[toolchain.sh](./toolchain.sh)** - Fetches the pinned toolchain and verifies its sha256 before extracting (CEF-001 amendment 2026-12-01); run by `mk/common.mk` with this repository's `TOOLCHAIN_ARGS` (`--lock` and `--dir`)
- **[check-signatures.py](./check-signatures.py)** - The consumer's `make check-signatures` (CML-002 items 2, 3 and 6): the window rules per file and the overlap check against the loader's windows under `signatures/loader/`, with the reviewed `signatures/no-loader-windows.txt` list
- **[check-pdb-requests.py](./check-pdb-requests.py)** - The PDB request-list checker (HOOK-004 limits; a kit file this repository does not run today)
- **[gen-sigtable.py](./gen-sigtable.py)** - Turns the committed `.sighash` windows of a set of image directories into the const table source (`civml_sig_table`); driven by `mk/sigtable.mk`
- **[check-vendor.py](./check-vendor.py)** - The kit's own pin verifier (CML-005 item 3): recomputes every hash of `pins.txt`, checks the roles, the kit version against `build-kit.txt` and the vendor tree for strays and links; run by `make verify-vendor`
- **[build-kit.txt](./build-kit.txt)** - The kit list: its version (`build-kit-version`) and every file with its role; the record's `kit` lines are checked against it
- **[check-sidecars.py](./check-sidecars.py)** - The module-sidecar reader and check (CML-005 item 8c; kit role `gate`): SDK-004's grammar and verdict order, each sidecar against the descriptor the loader's module host read back, the signature-image set, the default section and the announced capabilities; run by `make check-sidecars` through `mk/sidecars.mk`, and its `arena_budget` reads the one key `check-memory.py` needs
- **[sidecar-describe.cpp](./sidecar-describe.cpp)** - Host command that hands one module's four exports to the loader's `host_add_module` and prints the descriptor as the host recorded it (one command per module, built by the kit's `mk/sidecars.mk`)
- **[option-reads.cpp](./option-reads.cpp)** - Host command that runs one module's code through the loader's module host under one configuration, with the host table's `option_get` forwarded through a recorder, and prints every key the module asked for with the host's answer (one command per module, built by `mk/sidecars.mk`; CML-005 item 8d)
- **[check-option-reads.py](./check-option-reads.py)** - The option-reads check `make check-option-reads` runs (CEF-004 item 5): cases from each sidecar's option schema, one recorder run per case, and a failure on an undeclared read, a declared option never read, a grammar class not read or a run whose `module_init` never ran
- **[check-memory.py](./check-memory.py)** - The memory-budget gate (CML-005 item 8b; kit role `gate`): a module DLL's writable static data (read from its PE section table with `pereader.py`) plus its sidecar's `arena_budget_bytes` against its line in `tools/memory-budget.txt`; run by `make check-memory` (`mk/memory.mk`)

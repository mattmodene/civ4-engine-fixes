# vendor/loader/mk Index

**Purpose**: The loader's make includes vendored here (CEF-001 item 6; CML-005), byte-identical at the pinned commit. Lists direct children only.
**Last Updated**: 2026-12-20
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[common.mk](./common.mk)** - The pinned compiler (from `toolchain.lock`), the restricted C++20 and C11 flags, the CRT-free link, and the `add_dll`, `dll_rules` and `add_target_lib` macros. It finds `tools/toolchain.sh`, `toolchain.lock` and `support/minicrt.cpp` under `LOADER_PREFIX` (here `vendor/loader/`) and passes `TOOLCHAIN_ARGS` to the script; the Makefile sets both before including it
- **[native-test-core.mk](./native-test-core.mk)** - The generic half of the loader's native tests: host compiler under ASan and UBSan, `add_native_lib`, `add_native_test(NAME,SOURCES[,LIBS[,EXTRA_FLAGS]])`, `test-native` and `test` (CEF-001 amendment 2026-12-01 "relocatable build support")
- **[fixkit.mk](./fixkit.mk)** - The `fixkit` target library (log-line builder, self-disable, DLL entry point, register-call shim), its sources named under `LOADER_PREFIX`; a module names `fixkit` in `ARCHIVES`
- **[sigtable.mk](./sigtable.mk)** - The `sigtable` lookup library and the `sigtable_set` macro (one generated table and one `sigtable-<set>` data library per image set); a consumer sets `SIGTABLE_ORDER_ONLY` and `SIGTABLE_GEN_FLAGS` first and calls the macro once per set
- **[sidecars.mk](./sidecars.mk)** - The module-sidecar tooling's make fragment (CML-005 item 8c; kit role `build`): `check-sidecars` (the loader's module host compiled in place from `LOADER_SRC`, one descriptor-printing command per module, then the comparison), `selftest-sidecars` and `test-sidecar-corpus`; included by `mk/sidecars.mk`, which sets `LOADER_SRC`, `SIDECAR_MANIFEST`, `SIDECAR_PREP` and the `sd_module` lines

# vendor/loader/tests/gates Index

**Purpose**: The loader's fixtures of its gates, byte-identical to the loader's files at the pinned commit. Never compiled into a shipped DLL. Lists direct children only.
**Last Updated**: 2026-12-01
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[placeholder.cpp](./placeholder.cpp)** - The fixture DLL of the import and size gates: with no macro it imports only what the allow-list names (the control), and each `PLACEHOLDER_BAD_*` variant carries one import the gate must reject; built into `build/selftest/` by `mk/gates.mk`, never shipped
- **[static_ctor.cpp](./static_ctor.cpp)** - The `check-no-ctors` fixture: a global with a dynamic constructor (`STATIC_CTOR_BAD`), a `__builtin_cpu_supports` call (`STATIC_CTOR_CPU`) and the constant-initialised control; built as DLLs by `mk/gates.mk` so the planted objects come from the real compile
- **[no_stl_bad.cpp](./no_stl_bad.cpp)** - The `check-no-stl` planted violation (a `<vector>` include and use); read, never compiled
- **[no_stl_good.cpp](./no_stl_good.cpp)** - The `check-no-stl` control (allow-listed headers, banned words only in a comment and a string); read, never compiled

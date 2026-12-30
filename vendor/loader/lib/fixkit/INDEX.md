# vendor/loader/lib/fixkit Index

**Purpose**: The fix kit (kit role `fix-kit`), byte-identical at the pinned commit; built as the `fixkit` library by `vendor/loader/mk/fixkit.mk` and linked by naming it in the `ARCHIVES` argument of `add_dll`. Restricted subset. Its native tests are the loader's. Lists direct children only.
**Last Updated**: 2026-12-18
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[text.h](./text.h)** - The log-line builder (`Text`, `LogText`): appends, numbers, hex
- **[fmath.h](./fmath.h)**, **[bytes.h](./bytes.h)** - The shared single-precision steps and the word-wise byte routines (header-only)
- **[mod_gate.h](./mod_gate.h)** - The stand-down of a module that supports only some mods (header-only)
- **[disable.h](./disable.h)**, **[disable.cpp](./disable.cpp)** - `self_disable`: the all-or-nothing disable of a module with one logged reason
- **[engine_call.h](./engine_call.h)**, **[regcall.h](./regcall.h)**, **[regcall.cpp](./regcall.cpp)** - The typed engine-call seam and the register-convention call shim
- **[pe_text.h](./pe_text.h)** - The `.text` section of a loaded PE image from its own headers
- **[window_scan.h](./window_scan.h)** - The run-time scan of the exe's `.text` for one hashed window
- **[dllmain.cpp](./dllmain.cpp)** - The shared do-nothing DLL entry point

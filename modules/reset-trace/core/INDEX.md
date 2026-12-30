# modules/reset-trace/core Index

**Purpose**: The portable core of the reset-trace test module (modules/reset-trace/): no platform header, no allocation, restricted subset, compiled only with `CIV4CEF_TEST_BUILD`; tested natively in [tests/reset-trace/](../../../tests/reset-trace/INDEX.md). Lists direct children only.
**Last Updated**: 2026-12-14
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[reset_trace.h](./reset_trace.h)**, **[reset_trace.cpp](./reset_trace.cpp)** - The trace's exact line formats (`CIV4CEF-TEST-TRACE reset n=<n> at=<enter|exit>`, and the `reset trace on` and `reset trace off reason=<window-missing|window-ambiguous|entry-outside-text|detour-refused>` lines), the call count, and `register_trace`: locate `Recreate` (the table's window verified at its RVA, else a 16-aligned scan of `.text` that needs exactly one match, the whole window inside `.text`) and register the detour through an injected port. Gated out of every release by `tools/check-no-oracle.py` (needles ` reset n=` and `testbuild-`). Moved here from the minimap's core when the reset-trace module was made

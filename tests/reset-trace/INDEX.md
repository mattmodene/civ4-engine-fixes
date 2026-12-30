# tests/reset-trace Index

**Purpose**: Native tests (host compiler, ASan and UBSan, built with `CIV4CEF_TEST_BUILD`) of the reset-trace test module (modules/reset-trace/), registered in its `module.mk`, `make test`. The module through the loader's real host is [../loader-hosted/test_reset_trace.cpp](../loader-hosted/test_reset_trace.cpp). Lists direct children only.
**Last Updated**: 2026-12-14
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[test_reset_trace.cpp](./test_reset_trace.cpp)** - The core: the enter, exit, on and off lines' exact text, the call count, a verified table window registered by table with no scan, another build found by a 16-aligned scan on exactly one match (and a table RVA that does not verify falling back to it), and one WARN line and no detour for no window, no match, two matches, a window outside `.text` and a refused detour
- **[test_module.cpp](./test_module.cpp)** - The four entry points against a fake loader and the real generated table: the constant descriptor (exe target, presentation, `after-code-ready`, ABI 1.2, no scope), a host that cannot place the exe (one WARN, no scan, the module still loads), the scan over aligned offsets inside `.text` only, one match giving one exe-window detour at that rva, two matches or a refused detour giving one WARN and a loaded module, and the replacement logging enter and exit around the original and returning its result

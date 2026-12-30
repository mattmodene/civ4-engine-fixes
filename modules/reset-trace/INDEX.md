# modules/reset-trace Index

**Purpose**: The reset-trace TEST module (FIX-001 ledger row 24): logs `CIV4CEF-TEST-TRACE reset n=<n> at=<enter|exit>` around each call of the renderer's `Recreate`, the one routine that resets the Direct3D 9 device, so a device reset between two captures is observed. A test artefact and nothing else: built only by `make build TEST_BUILD=1` (`build/test/reset-trace.dll`), staged only by `make stage-test` in the `kind=test` stage (CEF-006), listed only by a `purpose=test` profile; no release, for-play stage or fixes bundle ever holds it (`make check-no-oracle`, `make release`). It has its own exe plan, so a refused detour or a missing window disables or idles this module only and never touches the minimap fix. Lists direct children only.
**Last Updated**: 2026-12-14
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[module.cpp](./module.cpp)** - The four loader entry points. Declares the loader's needs bit `after-code-ready` (loader ABI 1.2, `abi_required=1.2`), so the loader holds it at start and starts it as soon as `code-ready` is delivered, with no mod-DLL write permission and no dependence on a mod DLL: `module_init` can then use `site_verify` on the exe, scan the Steam `.text` for the window at 16-aligned offsets (`vendor/loader/lib/fixkit/window_scan.h`, the scan the automation module uses) and register the detour at the one match, which the loader applies at once. The GOG table window is verified at its RVA, with no scan. A missing or ambiguous window, or a refused registration, is one WARN line and the module idles. Holds the oracle marker `CIV4CEF-TEST-ORACLE` (`make check-test-stage` requires it)
- **[module.mk](./module.mk)** - The DLL (only under `TEST_BUILD=1`; never in the release `DLLS`, so no size-budget line) and the native tests
- **[reset-trace.ini](./reset-trace.ini)** - The default configuration section: `enabled=true`, no other key (input of the test stage; never installed)

## Subdirectories

### [core/](./core/INDEX.md)
The portable core: the line formats, the call count and the locate-and-register logic, tested natively.

**View details**: See [core/INDEX.md](./core/INDEX.md)

### [test/](./test/)
The module's only sidecar, `reset-trace.module.ini` (there is no release sidecar), staged by `make stage-test` and compared with the descriptor by `make check-sidecars TEST_BUILD=1`.

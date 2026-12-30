# modules/minimap Index

**Purpose**: The minimap fix module (FIX-001): its exports and descriptor, its portable core, its default configuration and its build fragment. Lists direct children only.
**Last Updated**: 2026-12-01
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[README.md](./README.md)** - What the module does today, its classification and the reason (CEF-002 item 4), its configuration, its phases and its self-disable reasons
- **[minimap.module.ini](./minimap.module.ini)** - The module's metadata sidecar (SDK-004, CEF-004): a second statement of its descriptor, the signature-image builds and its options, checked by `make check-sidecars` and staged by `make stage-play`
- **[module.cpp](./module.cpp)** - The four exports and the descriptor; the two stdcall replacement functions that hand the engine's calls to the takeover; builds the hook table and resolves the mod-DLL accessors at `gamedll-ready`
- **[engine_glue.h](./engine_glue.h)**, **[engine_glue.cpp](./engine_glue.cpp)** - The platform half: a page-query view of engine memory and the cache's block from the system allocator (VirtualQuery, VirtualAlloc, VirtualFree). The only module file that includes a platform header
- **[minimap.ini](./minimap.ini)** - The module's default configuration section, every key documented; merged into the default configuration of both the for-play stage (`make stage-play`) and the test stage (`make stage-test`)
- **[module.mk](./module.mk)** - Adds `build/minimap.dll` and the module's native tests to the build

## Subdirectories

### [test/](./test/INDEX.md)
The test sidecar `make stage-test` stages with the test build (CEF-006).

**View details**: See [test/INDEX.md](./test/INDEX.md)


### [core/](./core/INDEX.md)
The portable core: the lifecycle shell, the per-build gate, the texture size policy, the lightmap core and cache, the engine-input reading, the create and fill takeover with the pixel-buffer check and the mod-export reader, and the test-only oracle. No platform header.

**View details**: See [core/INDEX.md](./core/INDEX.md)

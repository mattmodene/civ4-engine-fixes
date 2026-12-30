# exe-gog-4a0c27e6 Index

**Purpose**: Hashed signatures for the GOG build of `Civ4BeyondSword.exe` (PE TimeDateStamp 0x4a0c27e6, SizeOfImage 0xc0a000, image base 0x400000, file SHA-256 90dbdbdcbd6c631c9d575881d0241d9a2012b1a5957bacbe68212745da22174e). RVAs are relative to the image base. The build has no DRM stub, so its `.text` is matched as it lies on disk. Lists direct children only.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

The create and fill files carry the same mask and the same SHA-256 as the Steam file of the same function; only the RVA differs. The files added on 2026-12-01 (the files FIX-001 item 12 lists, and the `testbuild-` oracle files) each have a Steam counterpart with the same mask and hash (FIX-001 item 12). A `testbuild-` file is compiled into the signature table only by a test build. The files added on 2026-12-14, the `automation-` files and `testbuild-trace-recreate`, have no Steam counterpart: the `automation-` files are compiled only into the automation module's own table (mk/automation-sigtable.mk; the minimap's release table excludes them), which on Steam scans the `.text` for the same mask and hash at run time; the `testbuild-trace-recreate` file is the reset-trace test module's (its own table, test builds only), which on Steam is matched by a run-time scan like the automation windows. Their evidence is in the findings, section "The direct fill callers and the renderer reset".

## Files in This Directory

- **[minimap-create.sighash](./minimap-create.sighash)** - Entry window of the whole-map base texture create function (RVA 0x7a090)
- **[minimap-fill.sighash](./minimap-fill.sighash)** - Entry window of the whole-map base texture fill function (RVA 0x79bb0)
- **[minimap-create-tail.sighash](./minimap-create-tail.sighash)** - The create's tail from the byte after the loader's S3 window: the pixel-buffer build, the texture wrap call, the fill call and the return (RVA 0x7a18c); carries the evidence of the create's calling convention
- **[minimap-texture-wrap.sighash](./minimap-texture-wrap.sighash)** - The whole texture wrap: the manager getter, the texture factory and the kind-of test, and the store into the holder (RVA 0x7a2a0)
- **[pixel-buffer-ctor.sighash](./pixel-buffer-ctor.sighash)** - The whole pixel-buffer constructor (RVA 0x50ecd0)
- **[texture-from-pixels.sighash](./texture-from-pixels.sighash)** - The whole texture factory (RVA 0x299720)
- **[texture-manager-get.sighash](./texture-manager-get.sighash)** - The whole texture-manager singleton getter (RVA 0xa55b0)
- **[object-kind-of.sighash](./object-kind-of.sighash)** - The whole object kind-of test (RVA 0x5ab00)
- **[testbuild-oracle-fill-sampler-call.sighash](./testbuild-oracle-fill-sampler-call.sighash)** - TEST BUILDS ONLY: the fill's shade branch with the cache-builder call and the sampler call (RVA 0x79e3c)
- **[testbuild-oracle-terrain-sampler.sighash](./testbuild-oracle-terrain-sampler.sighash)** - TEST BUILDS ONLY: the whole terrain normal sampler (RVA 0xb8c00)
- **[testbuild-oracle-terrain-normal-cache.sighash](./testbuild-oracle-terrain-normal-cache.sighash)** - TEST BUILDS ONLY: the whole terrain normal-cache builder (RVA 0xb8f80)
- **[automation-fill-light.sighash](./automation-fill-light.sighash)** - AUTOMATION MODULE ONLY: the whole Rebuild Terrain Light routine, `fill-light` (RVA 0x455f0)
- **[automation-fill-rebuild.sighash](./automation-fill-rebuild.sighash)** - AUTOMATION MODULE ONLY: the whole ReBuildTerrain routine, `fill-rebuild` (RVA 0x435a0)
- **[testbuild-trace-recreate.sighash](./testbuild-trace-recreate.sighash)** - TEST BUILDS ONLY: the entry of the renderer's `Recreate`, the device-reset trace (RVA 0x5a4f90); compiled only into the reset-trace test module's own table (`mk/reset-trace-sigtable.mk`), which on Steam matches the same mask and hash by a run-time scan

- **[pak-mapping-catalog-call.sighash](./pak-mapping-catalog-call.sighash)** - pak-mapping module: The start-up stretch with the call to the file catalog init (RVA 0x84b7); the patched call
- **[pak-mapping-key-read.sighash](./pak-mapping-key-read.sighash)** - pak-mapping module: The read of the `DisablePAKMemoryMapping` key (RVA 0x874b)
- **[pak-mapping-flag-store.sighash](./pak-mapping-flag-store.sighash)** - pak-mapping module: The store of the mapping flag (RVA 0x87c7)
- **[pak-mapping-flag-load.sighash](./pak-mapping-flag-load.sighash)** - pak-mapping module: The load of the mapping flag at an archive open (RVA 0x285df0)
- **[pak-mapping-map-gate.sighash](./pak-mapping-map-gate.sighash)** - pak-mapping module: The gate on the open flag and the call to the mapper core (RVA 0x288ddb); verified only
- **[pak-mapping-section-lookup.sighash](./pak-mapping-section-lookup.sighash)** - pak-mapping module: The entry of the ini section lookup (RVA 0x293490)
- **[pak-mapping-key-lookup.sighash](./pak-mapping-key-lookup.sighash)** - pak-mapping module: The whole ini key lookup, its not-found return included (RVA 0x293510)

Each `pak-mapping-*` window matched exactly once in the GOG exe's code, by hash, on 2026-12-28 (binary-derived, permission entry `civ4`); they are compiled into the pak-mapping module's own table only.

## Related

- [Minimap engine findings](../../docs/minimap-engine-findings.md) - the cross-build result
- [Parent: signatures](../INDEX.md)

# exe-steam-53869b61 Index

**Purpose**: Hashed signatures for the Steam build of `Civ4BeyondSword.exe` (PE TimeDateStamp 0x53869b61, SizeOfImage 0xc15000, image base 0x400000). RVAs are relative to the image base; windows are matched against the decrypted `.text` at `code-ready`. Lists direct children only.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[minimap-create.sighash](./minimap-create.sighash)** - Entry window of the whole-map base texture create function (VA 0x47a430, RVA 0x7a430)
- **[minimap-fill.sighash](./minimap-fill.sighash)** - Entry window of the whole-map base texture fill function (VA 0x479f50, RVA 0x79f50)

- **[minimap-create-tail.sighash](./minimap-create-tail.sighash)** - The create's tail (RVA 0x7a52c)
- **[minimap-texture-wrap.sighash](./minimap-texture-wrap.sighash)** - The whole texture wrap (RVA 0x7a640)
- **[pixel-buffer-ctor.sighash](./pixel-buffer-ctor.sighash)** - The whole pixel-buffer constructor (RVA 0x510da0)
- **[texture-from-pixels.sighash](./texture-from-pixels.sighash)** - The whole texture factory (RVA 0x299ee0)
- **[texture-manager-get.sighash](./texture-manager-get.sighash)** - The whole texture-manager singleton getter (RVA 0xa5910)
- **[object-kind-of.sighash](./object-kind-of.sighash)** - The whole object kind-of test (RVA 0x7650)
- **[testbuild-oracle-fill-sampler-call.sighash](./testbuild-oracle-fill-sampler-call.sighash)** - TEST BUILDS ONLY: the fill's shade branch with the cache-builder and sampler calls (RVA 0x7a1dc)
- **[testbuild-oracle-terrain-sampler.sighash](./testbuild-oracle-terrain-sampler.sighash)** - TEST BUILDS ONLY: the whole terrain normal sampler (RVA 0xb8ea0)
- **[testbuild-oracle-terrain-normal-cache.sighash](./testbuild-oracle-terrain-normal-cache.sighash)** - TEST BUILDS ONLY: the whole terrain normal-cache builder (RVA 0xb9220)
- **[pak-mapping-catalog-call.sighash](./pak-mapping-catalog-call.sighash)** - pak-mapping module: The start-up stretch with the call to the file catalog init (RVA 0x8927); the patched call
- **[pak-mapping-key-read.sighash](./pak-mapping-key-read.sighash)** - pak-mapping module: The read of the `DisablePAKMemoryMapping` key (RVA 0x8bbb)
- **[pak-mapping-flag-store.sighash](./pak-mapping-flag-store.sighash)** - pak-mapping module: The store of the mapping flag (RVA 0x8c37)
- **[pak-mapping-flag-load.sighash](./pak-mapping-flag-load.sighash)** - pak-mapping module: The load of the mapping flag at an archive open (RVA 0x2865d0)
- **[pak-mapping-map-gate.sighash](./pak-mapping-map-gate.sighash)** - pak-mapping module: The gate on the open flag and the call to the mapper core (RVA 0x28962b); verified only
- **[pak-mapping-section-lookup.sighash](./pak-mapping-section-lookup.sighash)** - pak-mapping module: The entry of the ini section lookup (RVA 0x293d10)
- **[pak-mapping-key-lookup.sighash](./pak-mapping-key-lookup.sighash)** - pak-mapping module: The whole ini key lookup, its not-found return included (RVA 0x293d90)

Each `pak-mapping-*` window matched exactly once in a retained copy of the decrypted code, by hash, on 2026-12-28 (binary-derived, permission entry `civ4`); they are compiled into the pak-mapping module's own table only.

The other eleven carry the same mask and SHA-256 as the GOG file of the same site, and each of the nine added on 2026-12-01 matched exactly once over the whole decrypted `.text` in a test build's probe run (Proton, 2026-12-01); only the RVA differs.

The GOG build's windows, with the same hashes, are in [../exe-gog-4a0c27e6/](../exe-gog-4a0c27e6/INDEX.md).

## Related

- [Minimap engine findings](../../docs/minimap-engine-findings.md)
- [Parent: signatures](../INDEX.md)

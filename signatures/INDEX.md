# signatures Index

**Purpose**: Committed hashed signatures (CML-002 in civ4-mod-loader): one `*.sighash` file per site, grouped by the image they belong to. Lists direct children only.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

Only the hashed form is committed: a window length, a mask (`FF` compared, `00` wildcard), the SHA-256 of the window with every wildcard position set to zero, and a description in our own words. Raw signatures stay local and git-ignored. The format and its checker (`tools/hash-signature.py check`) belong to civ4-mod-loader.

No two windows of one image may overlap, and that includes the windows civ4-mod-loader publishes for its spike. A new window for an image already covered has to be checked against both sets.

## Subdirectories

### [loader/](./loader/INDEX.md)
The loader's own windows for the same images, vendored and hash-pinned (CEF-001 item 6), so `make check-signatures` can test for overlap across the two repositories. Not ours: never edited here.

**View details**: See [loader/INDEX.md](./loader/INDEX.md)

### [exe-steam-53869b61/](./exe-steam-53869b61/INDEX.md)
The Steam build of `Civ4BeyondSword.exe` (PE TimeDateStamp 0x53869b61): the minimap create and fill functions, the six direct-create windows and the three test-build oracle windows (the same masks and hashes as GOG's, found by the Steam probe run of 2026-12-01); and the seven windows of the pak-mapping module (2026-12-28).

**View details**: See [exe-steam-53869b61/INDEX.md](./exe-steam-53869b61/INDEX.md)

### [exe-gog-4a0c27e6/](./exe-gog-4a0c27e6/INDEX.md)
The GOG build of `Civ4BeyondSword.exe` (PE TimeDateStamp 0x4a0c27e6): the minimap create and fill functions and nine more windows (the direct create and the test-build oracle), with the same hashes as the Steam files; and three GOG-only windows (2026-12-14): the automation module's two direct-fill routines and the reset-trace test module's renderer-reset window, which Steam finds by a run-time scan; and the seven windows of the pak-mapping module (2026-12-28).

**View details**: See [exe-gog-4a0c27e6/INDEX.md](./exe-gog-4a0c27e6/INDEX.md)

### [dll-c2c-r11687-6af40fb9/](./dll-c2c-r11687-6af40fb9/INDEX.md)
The Caveman2Cosmos game DLL as shipped at revision 11687 (PE TimeDateStamp 0x6af40fb9): the entry window of the plot class's signed-minutes latitude function (FIX-002 item 2).

**View details**: See [dll-c2c-r11687-6af40fb9/INDEX.md](./dll-c2c-r11687-6af40fb9/INDEX.md)

### [dll-bts-gog-4a0c246c/](./dll-bts-gog-4a0c246c/INDEX.md)
The GOG build of the stock Beyond the Sword game DLL (PE TimeDateStamp 0x4a0c246c): the plot latitude function's window, the same mask and hash as the Steam file.

**View details**: See [dll-bts-gog-4a0c246c/INDEX.md](./dll-bts-gog-4a0c246c/INDEX.md)

### [dll-bts-steam-53674f83/](./dll-bts-steam-53674f83/INDEX.md)
The Steam build of the stock Beyond the Sword game DLL (PE TimeDateStamp 0x53674f83): the plot latitude function's window.

**View details**: See [dll-bts-steam-53674f83/INDEX.md](./dll-bts-steam-53674f83/INDEX.md)

## Files

- **[no-loader-windows.txt](./no-loader-windows.txt)** - The reviewed list of images the loader publishes no windows for, each with the loader pin it was reviewed at; `vendor/loader/tools/check-signatures.py` fails a stale line (the image has no window here, the loader now has windows for it, or the pin moved).

## Related

- [Minimap engine findings](../docs/minimap-engine-findings.md)
- [Parent: civ4-engine-fixes](../INDEX.md)

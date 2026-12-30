# dll-c2c-r11687-6af40fb9 Index

**Purpose**: Hashed signature for the Caveman2Cosmos `CvGameCoreDLL.dll` as shipped at revision 11687 (PE TimeDateStamp 0x6af40fb9, CodeView age 1). The window is an entry window, verified at the symbol address the user's own PDB map gives (offset 0). Lists direct children only.
**Last Updated**: 2026-12-22
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

The loader publishes no windows for a game DLL, so this image is listed in [no-loader-windows.txt](../no-loader-windows.txt) with the loader pin. No byte of the DLL is here: the window is a mask and a hash.

## Files in This Directory

- **[latitude-minutes.sighash](./latitude-minutes.sighash)** - Entry window of the plot class's signed-minutes latitude function (64 bytes; the one detour target of the C2C latitude adapter)

## Related

- [FIX-002](../../docs/architecture/adrs/fix/FIX-002-latitude-delivery.md)
- [Parent: signatures](../INDEX.md)

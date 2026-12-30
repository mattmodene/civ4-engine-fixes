# dll-bts-steam-53674f83 Index

**Purpose**: Hashed signature for the Steam build of the stock Beyond the Sword game DLL (`CvGameCoreDLL.dll`, PE TimeDateStamp 0x53674f83). RVAs are relative to the image base. The stock DLL ships no PDB, so the window is matched at its RVA. Lists direct children only.
**Last Updated**: 2026-12-02
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

The loader publishes no windows for a game DLL, so this image is listed in [no-loader-windows.txt](../no-loader-windows.txt) with the loader pin. No byte of the DLL is here: the window is a mask and a hash.

## Files in This Directory

- **[latitude.sighash](./latitude.sighash)** - The plot latitude function's window (RVA 0x17eac0, 64 bytes; the same mask and hash as the other stock build)

## Related

- [FIX-002](../../docs/architecture/adrs/fix/FIX-002-latitude-delivery.md)
- [Parent: signatures](../INDEX.md)

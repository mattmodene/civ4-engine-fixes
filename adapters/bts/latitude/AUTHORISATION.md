# Stock BTS latitude adapter: authorisation

**Purpose**: The maintainer's authorisation for the stock Beyond the Sword latitude adapter's work on the game DLL, its date and limits, what was read from the DLL and how each fact is labelled (CEF-003 item 7, FIX-002 item 10).
**Last Updated**: 2026-12-02
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## The authorisation

- **Permission.** The maintainer keeps the list of what may be reverse engineered outside this repository (it covers the stock game DLL, which is not a mod, so no per-mod permission applies). Anything not listed there is prohibited: HALT and ask the owner. If the permission is removed or lapses, this adapter is withdrawn and the maintainer is told.
- **Unchanged limits.** A DRM-protected binary is never unpacked or stripped. The reads here were of the game DLLs, copied locally, and no protection was unpacked or stripped; published Firaxis source may be read, never copied.

## What was read from the DLL, and how it is labelled

The reads were made on local copies of the GOG and Steam game DLLs, outside every repository, under the authorisation above. The stock DLL ships no PDB.

| Fact | Label | Read |
|---|---|---|
| The byte offset of the plot's row field (a signed 16-bit field at byte 6 of the plot object), per build | `[binary: GOG and Steam DLL, the verified function's own load of the row]` | 2026-12-02 |
| The same offset, cross-checked against the class layout of the published Firaxis SDK (read, not copied) | `[source: published Firaxis SDK, the plot class]` | 2026-12-02 |
| Each build's identity (CodeView GUID and age) | `[binary: GOG and Steam DLL, the debug directory]` | 2026-12-02 |
| The latitude function's location, formula kind and callers | `[binary]`, see `docs/latitude-stock-bts.md` | 2026-12-02 |

The maintainer decided on 2026-12-02 that the row offset is read from each build's own DLL, since no PDB exists. The source cross-check is a second label for the same number, not a replacement for the binary read. The row offset is the one number recorded (in `builds_table.inc`).

## The hashed windows

The adapter finds its one detour target by hashed window (ladder rank 6), one directory per build:

- `signatures/dll-bts-gog-4a0c246c/latitude.sighash`
- `signatures/dll-bts-steam-53674f83/latitude.sighash`

Each is a 64-byte entry window with a mask and a SHA-256. The two builds' code sections are identical, so the two windows are too; one directory is still one build. Windows are published only in hashed form (CML-002).

## What is committed

**No bytes of either DLL are committed.** The repository holds the hashed windows (a mask and a hash), the one row-offset number and prose findings. The raw window bytes, any disassembly and the DLL copies stay on the maintainer's machine, git-ignored. `make check-nobytes` enforces this over the committed file set.

## Related

- [FIX-002](../../../docs/architecture/adrs/fix/FIX-002-latitude-delivery.md), Decision items 3 and 10
- [CEF-003](../../../docs/architecture/adrs/cef/CEF-003-adapter-layout-and-identity.md), item 7
- [Stock read](../../../docs/latitude-stock-bts.md)
- [Adapter README](./README.md)

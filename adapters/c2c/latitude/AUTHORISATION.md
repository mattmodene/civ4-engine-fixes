# C2C latitude adapter: authorisation

**Purpose**: The maintainer's authorisation for the Caveman2Cosmos latitude adapter's work on the mod's game DLL, its date and limits, what was read from the DLL and how each fact is labelled (CEF-003 item 7, FIX-002 item 10).
**Last Updated**: 2026-12-22
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## The authorisation

- **Permission.** The maintainer keeps the list of what may be reverse engineered outside this repository (it covers a Civ4 mod's game DLL, here Caveman2Cosmos's `CvGameCoreDLL`, and does not carry to other software). Anything not listed there is prohibited: HALT and ask the owner. If the permission is removed or lapses for this mod, the adapter is withdrawn and the maintainer is told.
- **Adapter scope.** The adapter declares no mod scope to the loader. It runs only on the mods its `mods` list names, by the active mod's folder name (`mod_gate`, CEF-003 item 5), and only where the hashed window verifies. No GUID or age check limits the build.
- **Unchanged limits.** The mod's source or binary is never copied into this repository (published source may be read, never copied), and a DRM-protected binary is never unpacked or stripped.

This is the per-mod authorisation CEF-003 item 7 requires, and the one FIX-002 item 10 names for C2C.

## What was read from the DLL, and how it is labelled

The reads were made on a local copy of the shipped DLL and its PDB, outside every repository, under the authorisation above.

| Fact | Label | Read |
|---|---|---|
| The DLL's identity (CodeView GUID and age) and where each latitude site is | `[binary: r11687 DLL]`, see `docs/latitude-coverage-c2c.md` for the read and its date | see that document |
| The hashed entry window matches the r11689 DLL exactly once (a count and an RVA only; the window's published RVA serves `make check-signatures`) | `[binary: r11689 DLL copy, scanned with the loader's host-side `civml-sigprobe`]` | 2026-12-08 |

The reads are not published sources, so neither is labelled `[documented]` or `[source]`. The adapter records no number read from the PDB's type information: the plot's row member is named (`CvPlot::m_iY`, as the mod's published source declares it, `[source]`) and its offset and type come from the user's own symbol map at run time.

## The hashed windows

The adapter finds its one detour target by symbol in the user's PDB map and verifies it with a hashed window before writing: `signatures/dll-c2c-r11687-6af40fb9/latitude-minutes.sighash`, a 64-byte entry window carrying a mask and a SHA-256, with its RVA, which the module sets aside (a PDB site's window starts at the symbol) and `make check-signatures` uses. The window is published only in hashed form (CML-002).

## What is committed

**No bytes of the DLL, and none of the PDB, are committed.** The repository holds the hashed window (a mask and a hash), the two requested names and prose findings. The raw window bytes, the PDB, any symbol map and any disassembly stay on the maintainer's machine, git-ignored. `make check-nobytes` enforces this over the committed file set.

## Related

- [FIX-002](../../../docs/architecture/adrs/fix/FIX-002-latitude-delivery.md), Decision items 2, 3, 9 and 10
- [CEF-003](../../../docs/architecture/adrs/cef/CEF-003-adapter-layout-and-identity.md), item 7
- [Coverage read](../../../docs/latitude-coverage-c2c.md)
- [Adapter README](./README.md)

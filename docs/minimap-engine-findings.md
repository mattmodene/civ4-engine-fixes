# Minimap Engine Findings for Spike S12

**Purpose**: What the engine's whole-map base texture create and fill functions receive, return and write: the texel format and orientation, how texture coordinates are derived (the overlay mapping), what a replacement must reproduce for the spike's "overlays line up" observable, and the hashed signatures of both functions. Input to FIX-001 and spike S12.
**Last Updated**: 2026-12-14
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

Evidence labels are those of the [CEF index](./architecture/adrs/cef/INDEX.md#evidence-labels): `[binary]`, `[source]`, `[relayed]`, `[observed]`, `[inferred]`, `[gap]`. A plain `[binary]` is the Steam build; `[binary: GOG exe]` is the GOG build, read statically from a local copy of the stub-free file; `[observed: run log]` is a line in a collected log of the loader's spike session D, and `[observed: owner]` is what the maintainer saw on screen (2026-11-29). Where a fact was checked by running the loader's own tools over a local copy, the text says so. The corrections of 2026-11-29 (from the GOG reading and the spike runs) are applied in place below.

Addresses are virtual addresses in the Steam build of `Civ4BeyondSword.exe`: PE `TimeDateStamp` 0x53869b61, `SizeOfImage` 0xc15000, image base 0x400000, no relocations. They are labels for that build only; a module finds both sites by hashed signature (CML-002 and HOOK-002 in civ4-mod-loader). The code was read only from a copy of the decrypted `.text` that the game wrote into its own crash dump. The protected file was never unpacked, and no process was attached to. No engine code is reproduced here; instruction shapes are described in words.

## Signatures

| Function | File (Steam) | Steam RVA | File (GOG) | GOG RVA | Length | Unmasked |
|---|---|---|---|---|---|---|
| Create | [minimap-create.sighash](../signatures/exe-steam-53869b61/minimap-create.sighash) | 0x7a430 | [minimap-create.sighash](../signatures/exe-gog-4a0c27e6/minimap-create.sighash) | 0x7a090 | 129 | 77 |
| Fill | [minimap-fill.sighash](../signatures/exe-steam-53869b61/minimap-fill.sighash) | 0x79f50 | [minimap-fill.sighash](../signatures/exe-gog-4a0c27e6/minimap-fill.sighash) | 0x79bb0 | 129 | 93 |
| Create, tail (pixel buffer, wrap, fill call, return) | [minimap-create-tail.sighash](../signatures/exe-steam-53869b61/minimap-create-tail.sighash) | 0x7a52c [observed: Steam probe] | [minimap-create-tail.sighash](../signatures/exe-gog-4a0c27e6/minimap-create-tail.sighash) | 0x7a18c | 265 | 225 |
| Texture wrap (whole) | [minimap-texture-wrap.sighash](../signatures/exe-steam-53869b61/minimap-texture-wrap.sighash) | 0x7a640 [observed: Steam probe] | [minimap-texture-wrap.sighash](../signatures/exe-gog-4a0c27e6/minimap-texture-wrap.sighash) | 0x7a2a0 | 150 | 118 |
| Pixel-buffer constructor (whole) | [pixel-buffer-ctor.sighash](../signatures/exe-steam-53869b61/pixel-buffer-ctor.sighash) | 0x510da0 [observed: Steam probe] | [pixel-buffer-ctor.sighash](../signatures/exe-gog-4a0c27e6/pixel-buffer-ctor.sighash) | 0x50ecd0 | 532 | 472 |
| Texture factory (whole) | [texture-from-pixels.sighash](../signatures/exe-steam-53869b61/texture-from-pixels.sighash) | 0x299ee0 [observed: Steam probe] | [texture-from-pixels.sighash](../signatures/exe-gog-4a0c27e6/texture-from-pixels.sighash) | 0x299720 | 323 | 291 |
| Texture-manager getter (whole) | [texture-manager-get.sighash](../signatures/exe-steam-53869b61/texture-manager-get.sighash) | 0xa5910 [observed: Steam probe] | [texture-manager-get.sighash](../signatures/exe-gog-4a0c27e6/texture-manager-get.sighash) | 0xa55b0 | 108 | 80 |
| Object kind-of test (whole) | [object-kind-of.sighash](../signatures/exe-steam-53869b61/object-kind-of.sighash) | 0x7650 [observed: Steam probe] | [object-kind-of.sighash](../signatures/exe-gog-4a0c27e6/object-kind-of.sighash) | 0x5ab00 | 51 | 51 |
| Oracle: fill's sampler call | [testbuild-oracle-fill-sampler-call.sighash](../signatures/exe-steam-53869b61/testbuild-oracle-fill-sampler-call.sighash) | 0x7a1dc [observed: Steam probe] | [testbuild-oracle-fill-sampler-call.sighash](../signatures/exe-gog-4a0c27e6/testbuild-oracle-fill-sampler-call.sighash) | 0x79e3c | 272 | 212 |
| Oracle: terrain sampler (whole) | [testbuild-oracle-terrain-sampler.sighash](../signatures/exe-steam-53869b61/testbuild-oracle-terrain-sampler.sighash) | 0xb8ea0 [observed: Steam probe] | [testbuild-oracle-terrain-sampler.sighash](../signatures/exe-gog-4a0c27e6/testbuild-oracle-terrain-sampler.sighash) | 0xb8c00 | 724 | 672 |
| Oracle: normal-cache builder (whole) | [testbuild-oracle-terrain-normal-cache.sighash](../signatures/exe-steam-53869b61/testbuild-oracle-terrain-normal-cache.sighash) | 0xb9220 [observed: Steam probe] | [testbuild-oracle-terrain-normal-cache.sighash](../signatures/exe-gog-4a0c27e6/testbuild-oracle-terrain-normal-cache.sighash) | 0xb8f80 | 192 | 152 |

Each window starts at the function's entry. Relative call displacements and absolute addresses inside the image are masked. The Steam and GOG files of one function carry the same mask and the same SHA-256; only the RVA differs (see "Cross-build result").

- Each window meets the CML-002 minimum.
- `hash-signature.py check` passes on every file, for each image directory.
- Run locally, the loader's matcher (`core/sigmatch`) finds each window exactly once in the decrypted `.text`, at the RVA above, and not at all in the encrypted `.text` on disk.
- Neither window overlaps the loader's own windows for the same image. Its S3 window starts at the byte where the create window ends.

Nine more windows (GOG only; 2026-12-01, [binary: GOG exe]) are in the table above. The three oracle windows are committed as `testbuild-oracle-*.sighash` and are compiled into the signature table only by a test build.

- [binary: GOG exe] Each new window matches exactly once in the GOG `.text` as it lies on disk, at the RVA
  above (a masked SHA-256 scan of the whole section). Run together with this repository's existing GOG
  windows and the loader's vendored GOG windows, `hash-signature.py check` passes as one image (14 windows,
  no overlap). The create-tail window starts at the byte where the loader's S3 window ends.
- Masked, as in the existing windows: every rel32 call, every rel32 jump whose target lies outside the
  window, and every 4-byte value inside an instruction that falls inside the image. The second rule is
  value-based, so it also wildcards a few ModRM, SIB and displacement byte groups that happen to form an
  in-image value. That over-masks a little and never under-masks.
- Steam RVAs marked [inferred] come from Steam addresses already in this document (the create at 0x47a430,
  the wrap at 0x47a640, the pixel-buffer routine at 0x910da0, the fill at 0x479f50) and from the S3 window
  (0x7a4b1, 123 bytes), with the minimap's own code keeping its in-function offsets. The sampler's Steam RVA
  assumes the 0x2a0 shift stated under "Cross-build result" runs from GOG to Steam. None of these is
  confirmed until the Steam probe (FIX-001 item 12) logs a match.
- **Steam probe run, 2026-12-01** [observed: a test build under Proton, `probe-scan = full`; no bytes of the Steam exe were
  read, the loader's read-only hash match counted matches]. Every one of the nine windows (the GOG mask and hash, the RVA moved
  over every offset of the decrypted `.text`, 6,653,583 bytes) matched exactly once, at the Steam RVAs in the table; the
  five RVAs marked [inferred] above were right and the four [gap] ones are now found. The Steam `.sighash` files carry the
  GOG mask and hash at those RVAs. The run took 91.2 s (the scan is synchronous in the loader's `code-ready` phase; a
  release holds no probe). Of the eleven call edges the probe followed from the matched windows, seven landed on the
  address of the callee's matched window (`same=yes`) and four have no window on the far side:
  - **create-tail to fill, 0x479f50.** This is the Steam fill window's own address (RVA 0x79f50, the committed
    `minimap-fill.sighash`, a mandatory window the loader verifies at code-ready), so the edge is verified by a window. [binary: from
    the committed windows and the probe's logged target]
  - **create-tail to allocation and texture-manager-get to allocation, both 0x8f60f4.** The loader's committed `s4-detour`
    window for Steam (`signatures/loader/exe-steam-53869b61/s4-detour.sighash`, "the statically linked allocation routine", RVA
    0x4f60f4, the target of its in-game detour in Spike S4) is at exactly this address. So the edge is corroborated by the
    loader's window, and two call sites name it. At run time the module checks only that the two call sites agree and that
    the address is executable; the window is corroborating evidence, not a run-time check.
  - **normal-cache-builder to array-delete, 0x8f6480.** No window. It is 0x38c above the allocation routine, in the same
    statically linked runtime block [inferred]. It is called only by the test-build oracle. Whether it is the right
    function is evidence only a run can give (the oracle's Steam run completing with no fault and `failed=0`).
    **GOG comparison [binary: GOG exe, as recorded above]:** the findings do not record the GOG array-delete address. The
    GOG cache builder reaches the array delete through a jump thunk at 0x8f46b0 (see "Cache builder"), which is 0x390 above
    the GOG allocation routine at 0x8f4320. That is not the Steam offset of 0x38c, and a thunk is not the function it jumps
    to, so this is not corroboration. The GOG array-delete address is an open item.

### Cross-build result (Q4, 2026-11-29)

The GOG build of `Civ4BeyondSword.exe` is identified in civ4-mod-loader's `docs/spike-targets.md`, section "The GOG exe": PE `TimeDateStamp` 0x4a0c27e6, file size 12,473,656 bytes, file SHA-256 90dbdbdcbd6c631c9d575881d0241d9a2012b1a5957bacbe68212745da22174e, `SizeOfImage` 0xc0a000, no DRM stub (no `.bind` section, entry in `.text`), the same 3.19 version resource as Steam. This repository cites that record and does not repeat it. All of the following is [binary], from a local copy of the file; the matcher is `core/sigmatch`'s full scan over the whole `.text`.

| Window | As first published (Steam mask) against GOG | Found | Expected | After the Q4 change: Steam | After: GOG |
|---|---|---|---|---|---|
| Create | miss | 0 | 1 | 1 at 0x7a430 | 1 at 0x7a090 |
| Fill | miss | 0 | 1 | 1 at 0x79f50 | 1 at 0x79bb0 |

- **Why they missed.** The code is the same: the create and fill functions sit 0x3a0 lower in the GOG image, and the instructions are the same. The windows missed because the Steam masks had left data-segment absolute addresses unmasked (four in create, three in fill; the first masking pass left them unmasked). The data segment is laid out differently in the two builds, so those addresses differ.
- **The change.** Those seven 4-byte operands are now wildcards, in a window of the same position and length. The two windows stay at or above the CML-002 minimum (77 and 93 unmasked bytes, 35 and 40 distinct values). With them masked, one hash matches both builds; the Steam files were regenerated (they were never committed, so no published hash changed), and GOG files with the same hash and the GOG position were added.
- **Uniqueness.** Each window is found exactly once in its own image after the change. The windows of both repositories for each image (this repository's and the loader's, concatenated into one image) pass `hash-signature.py check` as one image, so there is no overlap in either build; the create window still ends where the loader's S3 window begins, in both builds.
- **Decoder coverage is unchanged.** [binary] The fill entry is in the loader's subset and the trampoline builder accepts it in the GOG build (6 stolen bytes, an 11-byte trampoline). The create entry begins with the same frame setup, whose FS-prefixed first instruction the decoder now accepts, as in Steam.
- **Same function, same behaviour.** [binary] The GOG create function has the same rounding sequence and the same first width compare against the same 2048 operand (VA 0x47a160 in GOG), which the loader's S3 window covers. [binary: GOG exe] The fill body, the texel format and orientation, and the pixel-buffer layout have since been compared on GOG: they agree with the Steam description below. GOG's data addresses: the terrain-graphics global at VA 0xc8733c, the scale global at VA 0xc873a4, and the terrain sampler at VA 0x4b8c00 (0x2a0 from Steam's, not 0x3a0: library code moves by different amounts than the minimap's own functions). [binary: GOG exe] The **fill's** calling convention is now verified on GOG (see Colours); the **create** convention was read from the exe on 2026-12-01 and agrees with Steam's (stdcall `(holder, shade)`, 8 bytes; see "The create function"), so the per-build gate's GOG create entry is lifted. [binary: GOG exe] The evidence lies after the 129-byte create window, in the create-tail window. A build without a recorded gate entry still disables the module with `unknown-build`.
- **Hard-coded addresses.** The addresses in the sections above (the scale global at VA 0xc2a39c, the matrix function, the texture helpers) are Steam's. The data addresses inside the seven operands above differ in the GOG build, so these are very likely different there too (not looked up); a module must locate them by signature or by following the located function, never by the Steam address.

## Prologues and the decoder subset

- **Fill, VA 0x479f50.** [binary] The first instruction alone covers the entry patch (6 bytes). It is **in** the loader's decoder subset. Run locally, the loader's trampoline builder accepts it (6 stolen bytes).
- **Create, VA 0x47a430.** [binary] The function opens with a standard compiler exception-frame prologue, and its first instruction (6 bytes) uses a prefix form. The first byte is the `64` (FS segment) prefix of the standard SEH frame. The loader's decoder now accepts that one prefix (FS override on an absolute memory operand), so the trampoline builder accepts the site and S12 detoured create.
  - The decoder accepted only unprefixed forms when this was first measured; the subset was extended for this one prefixed form.
  - The form is not position dependent. It is copied unchanged.
  - The rest of that prologue lies after the 6-byte span.

## The create function (VA 0x47a430)

- **Call.** [binary] Two stack arguments, removed by the callee (8 bytes); `ecx` is not read. The first is a
**holder** object; the second is a **shading flag** that create passes on to fill. [binary: GOG exe] The
same holds in the GOG build: the function ends in a callee-pop return of 8 bytes, reads its first stack
argument as the holder and passes its second, the whole word, to fill as the last argument. `ecx` is
overwritten before it is read. Both GOG callers (VA 0x476f16 and 0x4776a3) push exactly two words. **The
create's calling convention is therefore verified on GOG** (2026-12-01). The evidence lies after the
129-byte create window, inside the new create-tail window.
- **Callers.** [binary] Two sites. Both pass as the holder the field at +0x18 of the engine's terrain-graphics object, reached as `[[0xc2a334] + 0x8c]`.
- **What it does**, in order [binary]:
  1. Computes the scaled size: grid width and height (through the `getGridWidth` and `getGridHeight` delay slots, VA 0xb78000 and 0xb78008) each times the scale global at VA 0xc2a39c.
  2. Rounds each dimension up to a power of two, then caps each at 2048 with an unsigned compare and a halving loop.
  3. [binary: GOG exe] Builds the pixel buffer. It copies the 0x44-byte static pixel-format record (GOG VA
     0xbaef40) into a stack local (a plain copy routine at 0x90f4f0, thiscall, one argument). It gets 0x70
     bytes from the engine's global allocation routine (GOG 0x8f4320, the loader's S4 site, cdecl). It runs
     the constructor at GOG 0x90ecd0 on them: thiscall `(this, width, height, const format*, levels,
     faces)`, five stack arguments, callee-pop (20 bytes), returning `this`. Create passes the capped width
     and height, the copied record, 1 and 1. The constructor:
     - copies the record to +0x08 and sets +0x4c to 0, +0x60 to the level count (a level count of 0 is
       computed by a helper), and +0x6c to the face count;
     - sets +0x64 to the record's bits per pixel divided by 8, or 0 for the record kinds 4 to 6 (the block
       compressed ones [inferred]);
     - computes the per-level width, height and byte offset (32-bit arithmetic with no overflow check, the
       level loop bounded by stack tables of 16 entries);
     - allocates one block through 0x921a50 (thiscall `(levels, faces, total bytes)`, which takes it from the
       same global allocation routine): the pixels first, then the three tables;
     - copies the tables in and sets the revision +0x68 to 1.
     It has **no size cap, no power-of-two requirement and no null check** after the allocation. On
     exhaustion the allocation routine's new-handler loop ends in the C++ runtime's out-of-memory throw
     (the import `std::_Nomemory`), so a failed allocation raises an exception instead of returning null.
     [binary: GOG exe] The static record as initialised in the file reads 32 bits per pixel, record kind 1,
     and four channel descriptors. It is [inferred] an RGBA 32-bit format, which fits the 4 bytes per texel
     of the crash case.
  4. [binary: GOG exe] Takes a reference on the buffer (an interlocked increment of +0x04): its count is 1 from here.
  5. Fills the whole buffer with all ones (0xFF bytes), starting at the level-0 pixel base (the double read under
     "Surface"; the byte count is bits-per-pixel divided by 8, times width, times height), and only then wraps it
     through the minimap's **texture wrap** (GOG 0x47a2a0, Steam 0x47a640
     [documented]). The wrap has a register convention: the buffer in `eax`, then two stack arguments (the
     holder, and a pointer to a slot that receives the stored texture with one more reference), callee-pop
     (8 bytes); it returns the slot pointer. Inside the wrap:
     - it gets the engine's texture-manager singleton (GOG 0x4a55b0, no arguments; it creates the 0x90-byte
       object on first use);
     - it calls the **texture factory** (GOG 0x699720). The factory is fastcall-shaped: format preferences
       in `ecx` (null, meaning the defaults 6, 3 and 2), a name in `edx` (GOG 0xc99b04, in zero-initialised
       data, so its text is a run-time value [gap]), then three stack arguments (the manager, the pixel
       buffer and a flag word, 0 here), callee-pop (12 bytes). It first looks the name up in the manager's
       cache and returns a hit unchanged. Otherwise it makes a new texture from the buffer through 0x910290
       (cdecl `(pixels, prefs*)`) and names it. Flag bit 0 would also enter it in the cache; stock passes 0;
     - it type-tests the result against the texture class (0x45ab00, thiscall `(object, class descriptor)`,
       the descriptor at GOG 0xbca91c), giving the texture or null;
     - it swaps the result into the holder at +4, releasing the old texture (an interlocked decrement, and at
       zero the object's first virtual function with argument 1) and taking a reference on the new one;
     - it **writes 0 to the byte at +0x3c of the stored texture with no null check**, and returns it in the
       slot with one more reference. Create then releases that extra reference.
  6. Calls fill for the full rectangle with its own shading flag.
  7. Releases its local reference.
- **Ownership after create** [binary: GOG exe]: the holder's +4 owns the texture (one reference). The
  texture owns the pixel buffer through its +0x38 (one reference). The engine releases both by reference
  count when a later create swaps in a new texture. Every object involved has an engine vtable and lives
  on the engine heap.
- **The texture class** [binary: GOG exe]: the factory's texture is 0x40 bytes, with its vtable at GOG
  0xacd0f0. The string `NiSourceTexture` lies right after the vtable in `.rdata`, and the class-name strings
  `NiDX9SourceTextureData` and its siblings are in the image. [inferred] So this is the engine's Gamebryo
  source texture made from Gamebryo pixel data, and the 0x70-byte buffer's layout (see "Surface") is that
  pixel-data class. Its +0x3c byte is set to 1 at construction and cleared by the wrap. [inferred] It is the
  "static" flag: clearing it keeps the CPU pixels after the device copy is made, so that fill's revision bump
  can cause a re-upload.
- **Where the device texture is made** (replaces the old [gap]). [binary: GOG exe] When the global byte at
  GOG 0xbafeb4 is non-zero (it is 1 in the file's initialised data; the run-time value is a [gap]), the
  factory asks the renderer at once, from inside create:
  - the texture's virtual function at vtable +0x4c (GOG 0x90fee0) calls the renderer singleton (GOG 0xbca6f0)
    through the renderer's vtable +0xdc;
  - ~~on failure the new texture is deleted and the factory returns null, and the wrap's +0x3c write then
    faults at address 0x3c~~ (**corrected 2026-12-02**: a device failure does not make the factory return null; the texture is returned with no device texture, see "Fill callers, debug entry points and the renderer side (2026-12-02)" below);
  - on success, when a second global (GOG 0xbca918, zero-initialised, run-time value [gap]) is set and the
    static flag is still 1, the texture's vtable +0x48 runs. [inferred] That drops the CPU pixels, which
    stock's later fill could not survive, so the flag is presumably clear in play.
  The renderer's own code, the device call and any device-size check inside it were not read [gap]. The old
  sentence "Nothing in create ... calls the Direct3D device" holds for create's own body only.
- **Texture size seen by the draw side** [binary: GOG exe]: the texture's width and height getters (vtable
  +0x3c and +0x40) return the device data's size when it exists, and otherwise the pixel buffer's level-0
  width and height. The texture-matrix function therefore divides by the device texture's size.
- **A preamble that does not matter to the texture** [binary: GOG exe]: before the size computation, create
  reads an option word through an engine singleton (GOG 0x411d50; +0xac, bit 6). When that bit is clear it
  calls a routine of the terrain-graphics object's lazily made sub-object (GOG 0x633c20, with a static
  object at 0xc99b10 and 1). The same pattern, with another static, comes before the terrain height build
  (GOG 0x476d4c). [inferred] It is a progress or status update. It has no effect on the texture.
- [binary: GOG exe] The singleton at 0x411d50 is also the "heartbeat" the fill calls per texel. Its +0x198
  block holds a periodic callback, run when an interval measured with `timeGetTime` has passed.

## The fill function (VA 0x479f50)

- **Call.** [binary] Six stack arguments, removed by the callee (24 bytes): the holder, then a rectangle `x0, x1, y0, y1` in the terrain object's extent units, then the shading flag. Create passes the full rectangle. [binary: GOG exe] `ecx` is not read; the shading flag is tested as a byte (only its low 8 bits count); the holder is the **value** stored at field +0x18 of `[[global] + 0x8c]`.
- **Units and clamps.** [binary] The rectangle is in the units of the engine's **terrain object** (`[[[0xc2a334] + 0x8c] + 4]`), whose fields +0x50 and +0x54 hold its extent A and B. Fill converts the rectangle to texels by multiplying by `scaledW / A` and `scaledH / B`. It clamps to `[0, scaledW]` and `[0, scaledH]`, the uncapped scaled size, never to the buffer. That is the overrun FIX-001 describes.
- **Other callers.** [binary] Two more call sites pass the full rectangle `[0, A) x [0, B)` with the shading flag clear. They are full rebuilds, not partial refreshes.
- **Surface.** [binary] The pixel buffer is reached as `[[holder + 4] + 0x38]`. Its fields [binary: GOG exe; observed: run log, where the logged Steam values fit this layout exactly]:
  - `+0x50`: the pointer to the buffer's single storage block; the pixel data starts there.
  - `+0x54`: a pointer to the per-level **width** table (one word per level, in texels). The level-0 width is `[[buffer + 0x54]]`.
  - `+0x58`: a pointer to the per-level **height** table. The level-0 height is `[[buffer + 0x58]]`.
  - `+0x5c`: a pointer to the per-level **byte-offset** table (levels + 1 words: entry 0 is 0, the last is the total).
  - Pixel base: `[buffer + 0x50] + [[buffer + 0x5c]]`, the second term being the level-0 offset, 0. (An earlier reading here took `+0x5c` as the base and `+0x50` as an offset, with one read missing; the spike's first fill refused the buffer because of it.)
  - `+0x60`: the level count (1 here); `+0x64`: bytes per texel, 0 for the compressed formats; `+0x68`: the revision, set to 1 at construction; `+0x6c`: the layer count (1 here).
  - `+0x08` to `+0x4b`: a copy of the 0x44-byte pixel-format record; `+0x04`: a reference count.
  - The allocator makes **one** heap block: the pixel data first, then the width, height and offset tables, in that order.
- **Row stride.** `[[buffer + 0x54]] x [buffer + 0x64]`: the level-0 width times the bytes per texel. Rows are packed; this is not a device pitch.
- **Return.** [binary] Nothing. On the way out it increments the counter at `[buffer + 0x68]` (a plain add, not an interlocked one [binary: GOG exe]) and frees a cached buffer the terrain object holds at +0x5c. [inferred] The counter is the "pixels changed" revision the renderer checks before it uploads again. [binary: GOG exe] Before its loops fill calls a routine on the terrain object (VA 0x4b8f80 in GOG), which [inferred] fills the +0x5c cache it frees at exit.

## Texel format

- [binary] Fill writes three bytes per texel, at byte offsets 0, 1 and 2 of the texel, from components 0, 1 and 2 of its computed colour. It never writes byte 3, which keeps the 0xFF that create set.
- [inferred] There are 4 bytes per texel in the crash case: the faulting allocation was exactly 1024 x 2048 x 4 bytes.
- [observed: owner] **The order is RGB**: byte 0 is red, byte 1 green, byte 2 blue. Established in game on 2026-11-29: the spike's fill in the other order turned the seas purple and the coasts orange, and in this order the colours were right [observed: run log for the two settings, `channels=bgr` and `channels=rgb`]. The colour type and the pixel-format record were not read.
- [binary] The image occupies the first `scaledW` texels of each of the first `scaledH` rows (the top-left corner, in memory order). The rest of a power-of-two texture stays 0xFF.

## Colours: a sun lightmap of the heightfield, not terrain colours

Established by a read-only static reading of the GOG exe on 2026-11-29 (17 functions read end to end; every external callee and global of the fill resolved). Nothing was run in the game, the Steam build was not opened for it, and no bytes or code are reproduced. Addresses are GOG virtual addresses (RVA = VA - 0x400000).

**What the image is.** [binary: GOG exe] The base image is a **lightmap**: the sun's lighting of the terrain heightfield, stored at half intensity. It has no per-terrain-type colour, and the fill reads no plot, feature, resource, water or fog data; its only grid inputs are the grid width and height. Each channel is computed independently:

- `d = -(Dir . N)`, not clamped;
- `C_k = clamp(0.5 * (d * Dif_k * s + Amb_k), 0, 1)` for k = 0, 1, 2, with `s = 1` unless the shade flag is set;
- the byte is `trunc(255 * C_k)`, truncating toward zero, written to bytes 0, 1 and 2 of the texel; byte 3 is untouched.

Here N is the bilinearly interpolated, normalised per-vertex normal at the texel's world position, Dir the sun's world direction, and Amb and Dif the light's ambient and diffuse colours, taken **unscaled** (the shader gets them multiplied by the light's dimmer field at +0xdc; the lightmap does not). The shader-constant name `mtxLightmap`, registered beside `f3SunLightDir`, `f3SunLightDiffuse` and `f3SunAmbientColor`, fits this reading.

**Two consequences** [inferred]: the world view changes with the image because the terrain shader samples it as a lightmap; and a flat full-intensity palette oversaturated the world view because stock values sit near half intensity (the 0.5 factor), so they are presumably doubled in the shader.

**Inputs, per fill** [binary: GOG exe]:

- The terrain-graphics global G at VA 0xc8733c; the scale global S at VA 0xc873a4 (the grid size times S gives the scaled size). `TG = [G+0x8c]`, `T = [TG+4]`.
- The terrain heightfield object T: cell sizes at +0x44 and +0x48 (float), height scale at +0x4c (float), vertex counts A and B at +0x50 and +0x54, the **height array** at +0x58 (one unsigned byte per vertex, row-major with stride A), the per-vertex normal cache at +0x5c (or 0). Its scene node is the pointer at T+0, and the node's translation (the "node origin") is at +0x88 and +0x8c **of the node**, `[[T]+0x88]` and `[[T]+0x8c]`, not of T [binary: GOG exe, the sampler and its cell-index routine, read 2026-12-01]. T's own +0x88 is something else: on Steam it held two words of text in the S12 diagnostic's first in-game run (Session G, G1, 2026-12-01) [observed: run log].
- The light object `[[G+0xac]]`: ambient at +0xe0, diffuse at +0xec, direction at +0x108 (three floats each; the dimmer at +0xdc is not used by the fill). [inferred] This is the layout of a directional light.
- The height bytes are generated by the engine from plot types and live only in T. A plot-based generator cannot reproduce them. Where and when they, and the sun vectors, change was not located [gap].

**Per-vertex normals** [binary: GOG exe]: the fill rebuilds the normal cache once per call (VA 0x4b8f80) and frees it at exit. Each cell has two face normals from the height differences, scaled by the height scale and cell sizes; [binary: GOG exe, read 2026-12-01] cell (i, j) is split along the diagonal from vertex (i+1, j) to (i, j+1), its faces being (v00, v10, v01) with normal `(-(h10-h00)*hs*cy, (h01-h00)*hs*cx, cx*cy)` and (v10, v11, v01) with `(-(h11-h01)*hs*cy, (h11-h10)*hs*cx, cx*cy)`, each normalised (the y signs follow from vertex rows running south, below); a vertex normal is the **unweighted sum of the six unit face normals** that touch it, normalised, with a zero vector below 1e-6; faces outside the grid count as (0, 0, 1).

**Per-texel mapping** [binary: GOG exe]: the world position is `(xmin + c * dx, ymax + r * dy)` from the world rectangle of Orientation below; the cell index is the truncated, clamped position over `(A-1) * cell`, the position being `u = x - originX` across and `v = originY - y` down [binary: GOG exe, read 2026-12-01]: vertex (i, j) is at `(originX + i * cellX, originY - j * cellY)`, so the node origin is vertex (0, 0) and height row 0 is the row nearest the origin's y; for the grid to cover the rectangle the origin must be its north-west corner `(-ex/2, +ey/2)`, making row 0 the northern row [inferred; the S12 diagnostic's origin check tests it in game]; the blend is along x on the cell's two vertex rows, then along y, and normalised; if either neighbour index is past the grid the normal is (0, 0, 1); the sampler's water branch is turned off by the fill. The lighting routine is at VA 0x47a340 (custom register convention) [binary: GOG exe]; the sampler, the cache builder and the fill's use of them are set out below. The fill also calls a heartbeat routine on every texel (VA 0x411d50), which is [inferred] a message pump and not needed.

- **Sampler** [binary: GOG exe] GOG 0x4b8c00: stdcall `void (T*, const float* pos, float* normal_out,
  uint32_t water)`, callee-pop (16 bytes). It reads `pos[0]` and `pos[1]` (x and y) and not `pos[2]`; the
  fill passes `{x, y, 0}`. It writes three floats to `normal_out`. The return value is unused: `eax` is
  left over and the x87 stack is balanced on return. It saves and restores `ebx`, `esi`, `edi` and `ebp`.
  Only the low byte of `water` is tested. When that byte is non-zero the sampler reads the water level at
  `[[G+0x8c]+0x2c]` and a height routine (GOG 0x4b7d80), and returns (0, 0, 1) below water. The fill passes
  0. When the cell index plus one reaches A or B it returns (0, 0, 1) without normalising. Otherwise it
  blends four vertex normals and normalises the result in place (GOG 0x404890).
- **Where the vertex normals come from** [binary: GOG exe]: the per-vertex fetch (GOG 0x4b8b90) reads the
  cache at T+0x5c when it is non-null (12 bytes per vertex, row stride A). **When the cache is null it
  computes the normal on the fly** through a separate routine (GOG 0x6b6580), from the height array, the
  vertex counts, the cell sizes and the height scale. Whether that gives the same values as the cache is
  not established [gap]. This is why the oracle must build the cache first.
- **Cache builder** [binary: GOG exe] GOG 0x4b8f80. Input `edi` = T, no stack arguments, plain return. It
  saves and restores `ebx`, `ebp` and `esi`, leaves `edi` unchanged, and changes `eax`, `ecx` and `edx`. It
  sets up its own exception frame. It frees an existing T+0x5c block with the C++ runtime's array delete
  (through the exe's jump thunk at 0x8f46b0), builds the normals through 0x6b5f40 and 0x6b61f0, frees its
  temporary block the same way, and stores the new cache at T+0x5c. Its allocations go through the global
  allocation routine, so exhaustion throws. Its memory need is about 36 bytes a vertex, not the 12 of the final cache:
  temporaries of 24 bytes for each of (A+1)(B+1) vertices and the cache of 12 for each of A*B [inferred from the
  g1 diagnosis: about 109 MB at 2129 x 1425 vertices, about 486 MB at 4113 x 3281], which the oracle's estimate uses.
- **The fill's use of them** [binary: GOG exe]: the fill calls the builder once before its loops. It calls
  the sampler once per texel with T = `[[G+0x8c]+4]` (call site GOG 0x479f47) and frees T+0x5c with the
  array delete at exit, zeroing the field. The sampler has a second caller, at GOG 0x5fdfbd.

**The shade flag is never set by stock callers** [binary: GOG exe]. Both create callers (VA 0x476f16 and 0x4776a3) and both direct fill call sites (VA 0x4435d1 and 0x445610; corrected 2026-12-02: 0x4455f0 is the entry of the function that holds the second call, not a call site) pass 0, so the shadow-mask builder (VA 0x47a7c0) never runs in stock. Its mask is addressed in vertex-spacing units while the fill reads it in texel units, which supports the reading that the path is dead [inferred].

**Cost** [inferred; nothing was measured]: about 1.16 million texels at an assumed 132x88 map and a scale of 10; 389 to 456 ms [observed: run log] is then about 1,000 cycles per texel. The cost is x87 arithmetic, about 10 control-word reloads and about 10 status-word compare sequences per texel, divides in the cell index, and per-texel recomputation of the cell and its four normals. It is not locking and not a pathological algorithm. A single-precision scalar fill with row set-up hoisted and normals computed once was estimated at 12 to 25 ms for the texels and 5 to 10 ms for the normals, 15 to 40 times faster than stock. **Measured 2026-12-01** (the diagnostic run, one sample per size, [observed: run log]): the stock fill took 478.7 ms at 132x88 and scale 10 (149.4 ms before its texel loop, 329.3 ms in the loop) and 1,659.5 ms at 256x204 and scale 8 (609.5 ms and 1,050.1 ms); our fill took 89.3 ms (58.3 ms normals, 31.0 ms texels) and 274.3 ms (208.9 ms and 65.4 ms), that is 5.4 and 6.1 times faster. **The 15 to 40 times estimate is not borne out.** The stock figure includes the diagnostic's own work inside the timed fill, which was not separated. Full table and caveats: FIX-001, Verification, item 3.
**Per-build facts** [binary: GOG exe unless noted]: G and S are operands already masked in the published fill window (the fill's instructions at +0x72 and +0x51; their 4-byte operands, the addresses, are at +0x74 and +0x54 of the window, the two of its nine wildcard runs that the two instructions use), so a module reads them from the matched window and never hard-codes them; Steam's values are 0xc2a334 and 0xc2a39c [documented, above]. The field offsets of T and the light object are the same in Steam by [inferred] code identity; they were **unconfirmed** until the Steam read of 2026-12-01 (next paragraph). Library code (the sampler, the cache builder, the shared maths) moved by a different amount than the minimap's own functions, so no address of one build is derived from the other's by a fixed shift.

**Steam field offsets: the verdict of 2026-12-01 is plausible** [inferred from the run log; the values are `[observed: run log]`]. The diagnostic run read the GOG-derived fields on the Steam process in three runs (run folders 20261201-164946, 20261201-165113, 20261201-165225, steam build `0x53869b61`):

- **Values.** No structural check refused. Cell sizes 11.25 by 11.25 (T+0x44, +0x48), height scale 1 (T+0x4c), vertex counts A and B at T+0x50 and +0x54 (2129 and 1425 at 132x88; 4113 and 3281 at 256x204), the height array pointer non-null, the normal-cache pointer 0 on entry, light ambient 0.3 and diffuse 0.95 per channel, dimmer 1, and a direction vector of unit length (-0.567, 0.434, -0.700). The node origin read through the scene node, [[T]+0x88] and [[T]+0x8c], was (-11970, 8010) and (-23130, 18450): the north-west corner for the logged A and B, as the 2026-12-01 corrections below predict. Each vertex count minus one is 16 times the grid size plus one, at all three sizes [inferred, arithmetic].
- **Function.** Our fill, run on those fields, equalled the stock fill's output: 0 of 3,484,800 bytes differ at 132x88, and 9 of 10,027,008, each by 1, at 256x204 and scale 8. A wrong offset for the height array, the geometry or the light would not give that at 256x204. At 132x88 the comparison is weaker (see the open question in FIX-001, Verification, item 2: the fraction of nonzero texels was not logged).
- **Not covered.** The three runs read one light object and one terrain on one map type. The offsets were not checked by a second reading of the Steam binary, and the verdict says nothing about a different build. The guard FIX-001 names for a wrong offset (structural checks, then a comparison against the engine's own routines) held in these runs; the comparison made was the whole-image one, not the strided-sample oracle.

**The shade flag, measured** [observed: run log]: the flag was 0 (raw word 0) on every fill call logged, which is one call per run, three runs, each made through the create function with the full rectangle. The two direct full-rebuild callers (the GOG sites above, "never set by stock callers") were not seen in any run, so the static finding that they pass 0 is **not** confirmed in game and stays [binary: GOG exe] and [gap] for Steam. x87 control word at fill entry: 0x7f, 24-bit precision, in all three runs.

**Calling convention** [binary: GOG exe]: the fill's six-argument stdcall shape (24 bytes) is verified on GOG, so the loader's `unverified-calling-convention` gate can lift for the **fill** on GOG. It lifts for **create** as well: its GOG convention is verified too (stdcall `(holder, shade)`, 8 bytes; "The create function" above). On Steam the direct-create and oracle gates were lifted on 2026-12-01 [inferred from the identical masked windows: the same call sites, so the conventions read on GOG hold; observed: each Steam window matched once, see "Signatures"], with the four edges that had no window ruled in FIX-001 item 12.

## Orientation

- [binary] The world rectangle comes from VA 0x479450. With `ex = (A - 1) x cellX` and `ey = (B - 1) x cellY`, where cellX and cellY are the floats at +0x44 and +0x48 of the terrain object, it holds `{-ex/2, +ex/2, +ey/2, -ey/2}`. The two scale constants were read from `.rdata` as -0.5 and +0.5.
- [binary] Fill sets column 0 to the minimum world x and steps east by `ex / scaledW`. It sets row 0 to the **maximum** world y and steps toward the minimum by `ey / scaledH`.
- [inferred] So texture row 0 is the northern edge and the image is stored top-down: the first texture row shows the top grid row (H - 1) and the last image row shows grid row 0. [observed: owner] The spike's fill, drawn this way, showed the grid correctly oriented on screen (2026-11-29); [binary: GOG exe] the GOG world-rectangle and fill code agree.

## Texture coordinates: how layers map onto the texture

- [binary] The function at VA 0x47ad30 (called from VA 0x464e49) builds a 4x4 texture-coordinate matrix for the holder at +0x18. It recomputes `scaledW / textureWidth` and `scaledH / textureHeight` on **every** call, from:
  - the grid size and the **scale global**;
  - the texture object's own width and height (two virtual getters);
  - the terrain extent A, B and the cell sizes;
  - a minus-one factor on the vertical axis.
- [binary] It combines these through the `d3dx9` matrix helpers. The caller copies the result into a block of five 4x4 matrices of render constants.
- This settles FIX-001's open question: the draw side does **not** use a stored size. It derives the texture extent from the scale global each time.
- [inferred] Anything drawn through this matrix maps world positions onto the same texels fill wrote, because both use the same world rectangle and the same scale.
- [gap] Where the minimap's own overlay layers (territory colours, units, cities, the view rectangle) are drawn has not been located, nor whether they position themselves through this matrix or from grid coordinates.
- [gap] Whether the five-matrix block also feeds the 3D terrain shader. [inferred] It may: the same holder is involved.
- [binary] The scale global is read at 9 sites: create (2), fill (2), the shade-mask builder and its worker (3), and the matrix function (2). No instruction writes it with an immediate. [gap] Where it is set at run time is unknown.

## What the S12 replacement must reproduce

For the overlays to line up, a replacement create and fill (or any other takeover) must keep every reader of the texture consistent. The rules below are [inferred] from the facts above.

1. **One scale for everybody.** Whatever scale the replacement uses, the scale global must hold it before create, fill, the shade-mask builder and the matrix function run; or else the matrix function must be detoured as well. A texture built at a smaller scale while the global keeps the stock value makes the matrix stretch the image wrongly, and any stock writer that still uses the global overruns again.
2. **The same world-to-texel mapping.** Row 0 is the maximum-y (northern) edge and column 0 the minimum-x (western) edge. The mapping is linear across `(A - 1) x cellX` by `(B - 1) x cellY` onto `scaledW x scaledH` texels. [gap] Whether A and B equal the grid width and height or a multiple of them is not established, so a plot-based generator must log A, B, the cell sizes, the grid size and the plot size in the spike and check them before drawing per plot.
3. **The same layout.** Write into the engine's own pixel buffer, in the top-left `scaledW x scaledH` corner, with the bytes per texel and packed row stride read from the buffer, components in bytes 0 to 2 in RGB order and byte 3 left at 0xFF. Read the width and height from the buffer's level tables, not from direct fields, and refuse unless the level count and the layer count are both 1. Never write past the buffer's own width and height.
4. **Tell the renderer.** Increment the revision counter at `[buffer + 0x68]` after writing, as fill does. Otherwise the change may never be uploaded.
5. **An ordinary engine texture.** Keep the texture in the holder at +4, made by the engine's own path (the pixel-buffer routine at VA 0x910da0 and the wrap at VA 0x47a640), so that the engine's release and draw code treats it as its own.
6. **Honour the other fill callers.** The two direct full-rebuild calls (shading off) go through the detoured fill too, and must produce the same picture.
7. **Keep the stock colours.** [observed: owner] The base image also colours the world view's terrain (below), so a replacement that writes other colours changes the main map, not only the minimap.

## Creating our own texture at a chosen size

- [binary: GOG exe] The constructor accepts any width and height (no cap, no power-of-two test). The only
  limit in create's own path is the 2048 cap in create's compares.
- [inferred] A module can make the planned texture itself by repeating create's tail with its own size:
  the allocation, the constructor with the static format record, the all-ones clear, then the wrap or its
  three calls. The texture is then an ordinary engine texture that the engine's release and draw code
  treat as their own. FIX-001 item 11 gives the design.
- [gap] Which device size limit the renderer applies, and what it does with a texture that is not a power
  of two, were not read. ~~With the preload byte set, a device failure shows up as a null from the factory.~~ (Corrected 2026-12-02: it does not; see the section of that date below.)
- The least invasive way to get a fitting size remains writing the scale global before the stock create
  (the current route). It is limited to 2048 per side, powers of two and no block sampling.

## The base image also colours the world view

- [observed: owner] On 2026-11-29 the loader's spike prototype replaced the fill with a flat palette (one colour per terrain type, 12 entries) on a 132x88 map. The **world view's terrain** changed with it: in the wrong byte order it was wrong everywhere (ocean purple and black, coasts orange), and in the right order (RGB) it was correct in hue but oversaturated (bright blue ocean, bright green grass), as full-intensity values replaced a half-intensity lightmap [inferred]. The minimap itself showed the whole grid at the right size and orientation.
- [inferred] So the engine's minimap pixel buffer, or the texture made from it, is also sampled when the 3D terrain is drawn; this fits the earlier gap on whether the five-matrix block feeds the terrain shader. Where it is sampled has not been located [gap].
- Consequence for FIX-001: a replacement must keep the stock lightmap values. The owner chose to reproduce them (FIX-001, colour decision of 2026-11-29); the buffer is a lightmap (see Colours), which also explains the oversaturation.
- [observed: run log] Cost on that map (11,616 plots, 10 texels per plot, a 2,048 by 1,024 texture): the stock create and fill took 389 to 456 ms per rebuild; with the flat fill, 12 to 18 ms, the fill alone under 2 ms. The scale global was not written in these runs (the grid fits at the stock scale), so rule 1 is untested in game.

## Corrections to FIX-001

These were observations against the text of FIX-001 (Proposed). On 2026-11-29 they were applied to FIX-001, together with the spike results; the list is kept as the record of what changed.

- "The fill writes one BGR texel": the order is RGB, established in game [observed: owner] (see Texel format).
- "Past the end of the locked Direct3D surface", and strides "read from the locked surface": [inferred] the buffer is the engine's CPU-side pixel data, with a packed row stride, and no lock is taken in create.
- "The engine's own terrain colours", and a fill that "reads colour values as floats": [binary: GOG exe] the floats are a sun-lighting result over the heightfield normal, not per-terrain-type colours, and the buffer is a lightmap, not lit terrain colours. A plot-based generator cannot take them from this path.
- "How the draw path derives its texture coordinates" (listed as a gap): now [binary], from the scale global on every call (see Texture coordinates).
- "The exe's delay-import name list is not recorded": [binary] the exe's delay-import table lists 1,207 `CvGameCoreDLL.dll` names, `getGridWidth`, `getGridHeight`, `plotByIndex` and `getTerrainType` among them. `getTerrainType` has a single call site in the exe.
- "The fill obtains the grid width and height by indirect calls (VA 0xb78000 and 0xb78008), [inferred] the same two accessors": now [binary]. Those are the delay slots of `CvMap::getGridWidth` and `CvMap::getGridHeight`.

## Corrections of 2026-12-01 to this document

From the first in-game diagnostic run (a failed 132x88 run, whose node-origin read returned two words of text) and the static reading of the GOG exe that followed [binary: GOG exe, 2026-12-01]. The corrected text is applied in place in "Inputs, per fill", "Per-vertex normals" and "Per-texel mapping" above (the earlier diagnosis edit of the same day already made the three corrections below; this section dates them and keeps the old wording traceable). Each is confirmed on the Steam process by the three diagnostic runs of 2026-12-01, which logged the origin through the scene node and passed the A/B comparison.

| What | Earlier wording (until 2026-12-01) | Corrected | Evidence |
|---|---|---|---|
| Where the node origin is | "Its scene node's world translation is at +0x88 and +0x8c", read as offsets of the terrain object T | The origin is `[[T]+0x88]` and `[[T]+0x8c]`: the scene node is the pointer at T+0 and the offsets are the node's. T's own +0x88 is something else (two words of text on Steam) | [binary: GOG exe] sampler and cell-index routine; [observed: run log] the text at T+0x88 in the failed run, then origins (-11970, 8010) and (-23130, 18450) through the node |
| Which way the rows run | Rows north from (-ex/2, -ey/2); the origin-check assumed that corner | Vertex (i, j) is at (originX + i x cellX, originY - j x cellY): rows run **south** from the origin, and the origin is the north-west corner (-ex/2, +ey/2) | [binary: GOG exe] for the vertex positions; [inferred] for the corner; the logged origins equal it at 132x88 and at 256x204 [observed: run log] |
| The cell diagonal and y signs | The other diagonal and the opposite sign on the y component of the face normal (the lightmap maths claimed that "only this split gives six faces") | Each cell splits from vertex (i+1, j) to (i, j+1), with the face normals given under "Per-vertex normals"; both diagonals give six faces, so the earlier claim was wrong | [binary: GOG exe]; the A/B comparison passed with this split (0 and 9 unequal bytes) [observed: run log] |
| The routine FIX-001's Context calls `CreateTexture` | "the engine's `CreateTexture` routine (VA 0x910da0)" | 0x910da0 (GOG 0x90ecd0) is the pixel-buffer constructor. No device call is made there; the device texture is made by the renderer, through the texture factory, from inside the wrap when the preload byte is set | [binary: GOG exe] |
| The create's convention on GOG | "[gap] the create convention is not [verified]" | Verified: stdcall `(holder, shade)`, 8 bytes, `ecx` not read | [binary: GOG exe] |
| Where the device texture is made | "[gap] Where that upload happens has not been located"; "nothing in create ... calls the Direct3D device" | Through the factory's renderer call inside the wrap, when the preload byte is set. The renderer side was not read | [binary: GOG exe]; renderer [gap] |

A fourth finding of the same diagnosis is about our diagnostic and not about the engine: the stock fill's timing split was first refused as "foreign" because the guard page held the first texel and a touch just below it, on the fill's own thread, counted as foreign. The cause of that touch was inferred to be a heap-block header ahead of the pixel data [inferred]. The guard now arms the first page wholly inside the pixel buffer; the re-run logged the touch as the fill's own thread at offset 0xfe0 from the first texel [observed: run log].

## The oracle's relief evidence (2026-12-02)

The test-build oracle (`modules/minimap/core/oracle.h`) once logged `max-normal-diff-micro=none max-byte-diff=0` on the Steam terrain save (1677 hills, 530 peaks). That result could not show the engine's heights were non-flat: the module's side gave no normal, so no normal was ever compared, and a flat engine with a flat module would also give a byte difference of 0. The oracle now compares normals on every sampled texel and carries relief evidence on its line (the field meanings are the header comment's too):

- **`normal-samples=<n>`**, **`max-normal-diff-micro=<n>`** and **`normal-mismatch=<n>`**: `normal-samples` and `normal-mismatch` are always printed (0 samples means nothing was compared, never a clean result). the engine's normal for the texel (its own sampler, after it builds its normal cache) against the module's own normal for the same texel (`texel_normal` in `lightmap.h`: the render's own steps, from the height bytes alone, never the engine's answer). The difference is in millionths, the largest over three components; a texel counts as a mismatch above 1000 millionths (about a thousand times the x87 against SSE difference). `none` only when no texel had two normals (`normal-samples=0`).
- **`nonflat=<n>`**: the number of sampled texels whose ENGINE normal is not straight up (|x| or |y| above 0.0001, or z below 0.9999). 0 on a flat map; well above 0 where there are hills and peaks. It counts the engine side only, so it is evidence about the engine's own terrain, not about our maths.
- **`h-min=<a> h-max=<b>`**: the smallest and largest height byte of the engine's height array (the input both sides read; the whole array, not only the sampled texels).

The walk covers the whole image: the configured stride (16) is raised until ceil(w/s) * ceil(h/s) fits the cap of 4096 samples (1872x1152 uses stride 24, 2048x1632 uses 29), so the last sampled row is within one stride of the last row. The first in-game run on the terrain save with a fixed stride of 16 hit the cap after about 35 of 72 rows, sampled only the ocean at the top and logged `nonflat=0` with `h-max=147`: a truncated walk looked like a pass. The line prints the stride used and `rows=<done>/<total>`; done below total would mean a truncated walk. The line is `... oracle: stride=<used> rows=<done>/<total> samples=<n> failed=<n> normal-samples=<n> max-normal-diff-micro=<n|none> normal-mismatch=<n> max-byte-diff=<n> worst-x=<n> worst-y=<n> nonflat=<n> h-min=<a> h-max=<b>`. A pass needs `rows` complete, `normal-samples` equal to `samples`, `nonflat` well above 0 on the terrain save, `normal-mismatch=0` and a small `max-normal-diff-micro` (a few millionths expected, not exactly 0), and `max-byte-diff` of 0 or 1. `failed` keeps its one meaning, a texel a source did not answer (on the module's side that includes a texel `texel_normal` refuses). [observed: native tests over fakes only; no in-game run of this line yet]


## Fill callers, debug entry points and the renderer side (2026-12-02)

Read under the owner's Civilization IV exception (root `AGENTS.md` § 8). Addresses are GOG virtual addresses (RVA = VA - 0x400000). `[binary: GOG exe]` is this reading; `[source]` is C2C's published `Sources/FInputDevice.h`, read and not copied.

Method for this section: static reading of the DRM-free GOG `Civ4BeyondSword.exe` (the file's SHA-256 is recorded in civ4-mod-loader's `docs/spike-targets.md`), a local copy outside every repository, read with `objdump` and a standard-library Python reader. Nothing was run, no Steam dump was read, no DRM was touched. No bytes or code are reproduced.

### Every caller of fill

[binary: GOG exe] The fill (VA 0x479bb0) has exactly **three** call sites and no other reference: no `jmp` to it, and its address appears nowhere in the file as a stored pointer.

| Call site | In function | Rectangle pushed | Shade flag pushed |
|---|---|---|---|
| 0x47a261 | create (0x47a090) | `0, A, 0, B` | create's own second argument |
| 0x4435d1 | 0x4435a0 | `0, A, 0, B` | literal 0 |
| 0x445610 | 0x4455f0 | `0, A, 0, B` | literal 0 |

A and B are the terrain object's vertex counts, `[T+0x50]` and `[T+0x54]` with `T = [[G+0x8c]+4]`; the holder is `[[G+0x8c]+0x18]` in all three.

- **Every stock fill is a full rectangle.** No stock caller passes a sub-rectangle.
- **Both create callers pass 0 as the shade flag:**
  - 0x4776a3 pushes a literal 0.
  - 0x476f16 pushes `ebp`. That register is zeroed at 0x476def and not written again before the push.
  - So every stock fill runs with the shade flag clear.
- **Correction applied in place (2026-12-02) to "The shade flag is never set by stock callers" above:** that paragraph named 0x4435d1 and 0x4455f0 together as "call sites". 0x4435d1 is a call instruction, but 0x4455f0 is a function entry; its call instruction is at 0x445610.

### What triggers the two direct callers

[binary: GOG exe] Each direct caller is a small function with no arguments, and each has **exactly one** reference in the image: a registration. Neither is called from game code.

- **0x4435a0: the developer-console command `ReBuildTerrain`.**
  - Registered by a static initialiser (0xa522e0) through the console registry routine 0x6a6ca0, with the help text "Rebuild Terrain and Lighting" and the group "Graphics".
  - The same registry holds `help`, `setGold`, `toggleDebugMode`, `AIPlay`, `SetPeakScale`, `SetHillScale`, `ForceLightingUpdate` and 74 registrations in all.
  - When run, it first calls the terrain rebuild 0x476bf0, which reaches create through 0x476dc0 (create call site 0x476f16), and then calls fill directly. One command therefore gives a create fill followed by a direct fill.
- **0x4455f0: the item "Rebuild Terrain Light" of the engine's debug menu.**
  - The menu is built by 0x616960, a virtual method of the class whose MSVC RTTI name is `CvGDebugMenu` (vtable 0xb07bbc). Its first item is "Debug Menu", and "Rebuild Terrain Light" sits between "Toggle Camera Flying" and "Rebuild Terrain".
  - The "Rebuild Terrain" item (0x4455d0) calls 0x4775d0, which holds the other create call site (0x4776a3).
- **How the debug menu opens:** routine 0x50dc00, called from the key handler 0x50e240 at 0x50e35f.
  - **Key:** the handler takes it when the key is 0x10 and the Ctrl flag is set.
  - **Key code** [source]: in the key enum `NONE` and `KB_NONE` are 0, so `KB_ESCAPE` is 1, `KB_A` is 13 and **0x10 is `KB_D`**. The exe's own character-to-key routine (0x61d250) maps 'A' to 13 [binary: GOG exe], which confirms the offset.
  - **Modifier:** the handler's second stack argument is bit 0 of the input event's modifier word (0x475eea), and that bit is `CTRL` in the header's `Modifiers` enum [source]. A cross-check: the handler tests `KB_F4` against bit 1, `ALT`.
  - **So the menu opens on Ctrl+D**, when all of these hold [binary: GOG exe]:
    - the game is not multiplayer (`CvGame::isGameMultiPlayer`, through the DLL's delay slots);
    - a `CvInitCore` field at +0x54 is 0. Its meaning is a [gap];
    - the cheat level at +0x210 of the engine singleton 0x411d50 is above 0.
  - **What sets the cheat level** [binary: GOG exe]:
    - the ini read sets it to 1 when the value read under the key `CheatCode` equals `chipotle` (0x4088ed to 0x4089e0);
    - a second writer, 0x475b20, compares an in-game input buffer against the same string. It is [inferred] the typed code.
- **The console's own open key and its gate were not traced** [gap].
- **No game event, option or Python call reaches either direct caller through a direct reference** [binary: GOG exe]. In normal play every fill comes through create. Whether a console command can be issued by another route (for example from a script) is a [gap].

### The renderer path behind vtable +0xdc

[binary: GOG exe] The renderer's own strings name the classes: `NiDX9Renderer` and `NiDX9SourceTextureData` (Gamebryo 2.0). The renderer singleton 0xbca6f0 is set by the base renderer constructor (0x8f54b0); the derived object's vtable is 0xad63a8.

- **Texture vtable +0x4c (0x90fee0).**
  - With no renderer it returns success.
  - Otherwise it calls renderer +0xdc. On a false result it returns false.
  - On success it checks the global 0xbca918 (see the last subsection).
- **Renderer +0xdc (0x99fa30).**
  - It takes the renderer's lock (`EnterCriticalSection` on renderer+0x54).
  - When the texture has no renderer data yet (texture+0x24 null), it builds it through 0x9a97a0, a cdecl routine taking the texture and the renderer.
  - It returns true when renderer data exists afterwards.
- **0x9a97a0 builds the renderer data.**
  - It allocates a 0x78-byte `NiDX9SourceTextureData` (vtable 0xad7368) from the global allocation routine, which throws on exhaustion.
  - It then reads the source pixel buffer (texture+0x38).
  - **If the pixel buffer is missing**, it logs "Failed to find texture %s" and substitutes a fallback pixel buffer (0x913b40, code 0x80000005).
  - **The size check is a power-of-two check, not a device-size check.**
    - When the level-0 width or height is not a power of two, it asks the renderer's capability word (renderer vtable +0x40, the field at renderer+0x3e8).
    - With flag 0x8 it carries on.
    - Otherwise it logs "Texture has bad dimensions: %s (%d x %d)". With flag 0x4 it converts the buffer and carries on. With neither flag it substitutes a fallback (code 0x80000006).
    - A failed conversion logs "Texture failed to convert: %s" and substitutes a fallback (code 0x80000004).
    - Each substitution sets the data's byte +0x60.
  - **The capability flags** come from the renderer's caps at +0xc4, tested for 0x2 and 0x100 (0x99e439 to 0x99e463):
    - 0x8 when the first bit is clear;
    - 0x4 when both bits are set;
    - 0 otherwise.
    - [inferred] These are D3DCAPS9 `TextureCaps` `POW2` and `NONPOW2CONDITIONAL`, so 0x8 means unrestricted sizes and 0x4 the conditional kind.
  - Finally it stores the data in texture+0x24 **whether or not the device texture was made**.
- **The device call (0x9a8da0).**
  - It records the level-0 width and height in data+0x54 and +0x58.
  - The level count is the buffer's own (+0x60), or 1 when the size is not a power of two and flag 0x8 is clear.
  - It applies a global skip-levels count (0xbcc0c0), clamped to levels minus one. With the minimap's single level the clamp makes it 0, so the size is not reduced.
  - It calls **`IDirect3DDevice9::CreateTexture`** (device vtable +0x5c, the device at renderer+0x84) with that width, height and level count, usage 0, the mapped format, **pool 1 (`D3DPOOL_MANAGED`)**, and no shared handle. The texture is kept in data+0x50.
  - **On failure:**
    - it logs "NiDX9SourceTextureData::CreateSurf> Failed CreateImageSurface - %s" and sets data+0x50 to 0;
    - for `E_OUTOFMEMORY` and `D3DERR_OUTOFVIDEOMEMORY` it also calls a reporter (0x415870) with the source file name and line 321. Whether that is fatal was not read [gap];
    - it returns false, and 0x9a97a0 then skips the upload (0x9a9360) and still stores the data.
  - **There is no compare against a device maximum size anywhere in this path.** A texture over the device's limit fails inside `CreateTexture` itself and takes the failure branch.
- **Correction applied in place (2026-12-02) to "Where the device texture is made" above.** That paragraph says that on failure the new texture is deleted and the factory returns null, so that the wrap's +0x3c write faults.
  - On a device failure that does not happen: the data object exists, +0xdc returns true, the factory returns the texture, and the texture simply has no device texture (data+0x50 = 0).
  - The null branch needs +0xdc to return false, which on this path would need the data allocation to fail, and that throws instead.
  - [inferred] So the null-texture fault is not reachable through a device failure. What the draw side does with a texture that has no device texture was not read (out of scope) [gap].
- **Reset handling.**
  - `NiDX9Renderer::Recreate` (0x9a4f90, named by its own log strings) calls `IDirect3DDevice9::Reset` (device vtable +0x40, 0x9a5337).
  - It then walks three renderer lists (renderer+0x6c8, +0x6d8 and +0x6e8) and re-runs renderer vtable +0xe0, +0xe8 and +0xec on their members (0x99fa90, 0x99fb30 and 0x99fb70).
  - Source-texture data is built by +0xdc and is entered on none of those lists, so the reset path does not touch it [binary: GOG exe].
  - [inferred] The device texture lives in the managed pool, which Direct3D 9 keeps across `Reset`, so the minimap texture needs no re-creation after a reset. Whether DXVK honours that for managed textures is not established here [gap].
  - What triggers `Recreate` in the game (a mode change, alt-tab, an options change) was not traced [gap].

### The preload byte and its companion

- **Preload byte 0xbafeb4** [binary: GOG exe]:
  - its file value is 1, in `.data`;
  - all three references read it (0x910252, 0x9102ff, 0x927040);
  - no absolute reference anywhere in the file points at it or at the 56 bytes below it.
  - [inferred] Nothing in the image writes it, so its run-time value is 1 unless code outside the image writes that address. No such writer is known.
- **The companion global 0xbca918** (`.bss`, zero-initialised) [binary: GOG exe]: it has one reference, the read at 0x90fefc, and no writer. [inferred] It stays 0, so the branch that would drop the CPU pixels after the device copy never runs.

## The direct fill callers and the renderer reset, for automation (2026-12-14)

A static reading of the DRM-free GOG copy only, under the owner's reverse-engineering permission for Civilization IV. The Steam executable was not read: its windows are found at run time by a hashed-window scan (below). No byte of the executable is in this repository; the windows are committed as mask plus hash only (CML-002). Addresses are GOG VAs (RVA = VA - 0x400000).

- **The ReBuildTerrain routine, 0x4435a0** [binary: GOG exe]:
  - it takes no argument and returns nothing: it reads no stack argument, writes `ecx` before any read of it, and ends with a plain `ret` (no callee cleanup). So it can be called as `void __cdecl f(void)`;
  - it reads the terrain-graphics global (0xc8733c), calls a terrain rebuild helper (0x476bf0, which takes its object in a register and saves every callee-saved register it uses), then reloads the global and calls the whole-map fill (0x479bb0, stdcall, six arguments) over the whole map: the call site at RVA 0x435d6 in the fill trace's labels;
  - it reads, unguarded, `[[G]+0x8c]`, then that object's +4 (the terrain object, whose +0x50 and +0x54 are the vertex counts) and +0x18 (the minimap holder). A null at any link faults. So the automation module checks that chain, and the holder's texture and pixel buffer, before it calls (modules/automation/core/direct_fill.h).
- **The Rebuild Terrain Light routine, 0x4455f0** [binary: GOG exe]: the same as ReBuildTerrain without the rebuild helper. The fill call site is at RVA 0x45615. It has the same convention, `void __cdecl f(void)`, and reads the same chain unguarded.
- **`NiDX9Renderer::Recreate`, 0x9a4f90** [binary: GOG exe]:
  - its convention is thiscall: the renderer comes in `ecx`, there is no stack argument (it ends with a plain `ret`), and it returns a bool in `al`;
  - it has three direct callers (0x9a5782, 0x9a57a7, 0x9a5d48), all of them calling its entry; no reference lands inside its first five bytes;
  - the loader's own trampoline builder, compiled locally from the loader's source and run over the GOG entry, accepts it: three instructions, five bytes stolen. So an entry detour through the loader's primitive is well formed on GOG. Whether it applies in the running game is a live observation.
- **Entry windows** (signatures/exe-gog-4a0c27e6/; each is unique over the whole GOG `.text` at any offset, at or above the minimum length and distinct-byte count, and overlaps neither another window here nor the loader's windows: `make check-signatures`):

  | File | RVA | Length | Masked | What is masked |
  |---|---|---|---|---|
  | `automation-fill-light.sighash` | 0x455f0 | 48 | 8 | the global's address operand, the fill call's displacement |
  | `automation-fill-rebuild.sighash` | 0x435a0 | 55 | 16 | the global's address operand (twice), both call displacements |
  | `testbuild-trace-recreate.sighash` | 0x5a4f90 | 84 | 24 | six call displacements |

  The two `automation-` windows are compiled into the automation module's own table only (mk/automation-sigtable.mk). The minimap's release table excludes them. The `testbuild-` window is compiled only into the reset-trace test module's own table (mk/reset-trace-sigtable.mk; the trace was moved out of the minimap test build, so the minimap's table excludes it too).
- **Steam** has no committed window for any of the three. The automation module scans the Steam `.text` at run time, at 16-byte-aligned offsets, for the GOG window (same mask and hash) through the loader's `site_verify`. It needs exactly one match, and otherwise refuses with `window-missing` or `window-ambiguous`. It locates from its `code-ready` phase handler, because the loader answers an exe `site_verify` only inside one of its callbacks; the first build located from the tick, where every call is `CIVML_ERR_PHASE`, and the first Steam run (2026-12-14) therefore logged `not-located by=scan matches=0` for both windows after about 3 ms, against about 190 ms for the reset trace's scan of the same `.text` [observed: loader log of that run; cause from the loader source, `core/modhost.cpp` `enter_call` and `tick_one`]. So that miss said nothing about whether the Steam entries match. **After the fix, the Steam entries matched** (2026-12-14, a test profile run): the code-ready scan found both routines with exactly one match each, Rebuild Terrain Light at rva 0x459d0 and ReBuildTerrain at 0x43940, each scan taking about 110 ms, and the reset trace's scan found `Recreate` at 0x5a6d70 [observed: loader log]. Both routines are 16-byte aligned on Steam, as on GOG, and match in every unmasked byte, so the shared compiler's alignment [inferred] held. The reset-trace test module does the same scan (the shared `vendor/loader/lib/fixkit/window_scan.h`) for `Recreate`. A detour is registered in `module_init` and an exe site verifies only from `code-ready`, so the module declares the loader's needs bit `after-code-ready` (loader ABI 1.2): the loader holds it at start and starts it as soon as `code-ready` is delivered, with no mod-DLL permission and no dependence on a mod DLL (HOST-002 rule 11), the scan runs inside `module_init` and its one match is registered and applied there. A missing or ambiguous match is one WARN line and no detour, and the module idles; it is its own module, so the minimap fix is never in its exe plan.
- Calling either routine from the automation module's tick (the Python thread, at the frame point where AgentRepl's console runs) ran with no fault on Steam, one direct fill each with `in-create=0` and `shade=0x00000000` (FIX-001 ledger row 15) [observed: loader log]. Whether it is safe on GOG, or at every frame point, is `[gap]`. The console command and the debug menu item run the same routines from the game's own UI thread.

## Related

- [FIX-001](./architecture/adrs/fix/FIX-001-minimap-replacement-whole-grid-view.md) - the minimap replacement decision
- [Signatures index](../signatures/INDEX.md)
- [Parent: docs](./INDEX.md)

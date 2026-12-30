// modules/minimap/core/pixel_buffer.h
//
// Purpose: how the minimap module reaches, checks and writes the engine's CPU-side pixel buffer (FIX-001
//          Decision item 4, fill bullet; docs/minimap-engine-findings.md, "The fill function", "Surface") as a
//          portable unit. It reads the buffer through an injected view of engine memory and hands back writable
//          pointers through an injected writer, so it includes no platform header and the native tests drive it
//          against a fake engine image. It accepts only a buffer that is exactly the planned one: one level, one
//          layer, 3 or 4 bytes a texel, level 0 exactly the planned texture, packed from offset 0, with the
//          tables where the engine's allocator puts them (the rule the loader's S12 prototype ran in game,
//          2026-11-29 and 2026-12-01). Anything else is a distinct refusal and nothing is written.
// Authors: Matt Modene (@mattmodene)
//
// The chain, from the holder (create's first argument and fill's first argument): the texture is the word at
// holder + 4, the buffer the word at texture + 0x38. The buffer's fields: +0x50 the pixel storage, +0x54 the
// per-level width table, +0x58 the height table, +0x5c the byte-offset table (levels + 1 words, the first 0 and
// the last the total), +0x60 the level count, +0x64 the bytes per texel, +0x68 the revision, +0x6c the layer
// count. The allocator makes one block: the pixel data first, then the three tables in that order.

#ifndef CIV4CEF_MINIMAP_PIXEL_BUFFER_H
#define CIV4CEF_MINIMAP_PIXEL_BUFFER_H

#include <stddef.h>
#include <stdint.h>

#include "modules/minimap/core/engine_inputs.h"

namespace civ4cef {
namespace minimap {

// A view of engine memory the module may write: returns a pointer to `length` writable bytes at `address`, or
// null when it cannot vouch for that range being mapped and writable. The real one is the module's (a page
// query); the tests give a fake image.
struct EngineWrite {
    void* (*writable)(void* context, uint32_t address, uint32_t length);
    void* context;
    // The protection of the page at `address` as the system reports it (the platform's own number; 0: unknown or not
    // committed), read only to say why a write was refused. Null in the native tests that do not need it.
    uint32_t (*protection)(void* context, uint32_t address);
};

// The texture and its size, as the plan says.
struct BufferPlan {
    uint32_t tex_w, tex_h;  // the texture: level 0 must be exactly this
    uint32_t img_w, img_h;  // the image in its top-left corner: no larger than the texture
};

// The accepted buffer: where the pixels are, how they are laid out, and the revision word.
struct PixelBuffer {
    uint8_t*  pixels;     // texel (0, 0): writable for `bytes` bytes
    size_t    bytes;      // the pixel data's own size: width * height * bpp
    uint32_t  width;      // level 0, in texels
    uint32_t  height;
    uint32_t  bpp;        // 3 or 4
    uint32_t* revision;   // the buffer's revision counter, writable
};

enum class BufferRefusal : uint32_t {
    None = 0,
    HolderNull,           // the holder is 0
    TextureUnreadable,    // the word at holder + 4 cannot be read
    TextureNull,
    BufferUnreadable,     // the word at texture + 0x38 cannot be read
    BufferNull,
    FieldsUnreadable,     // the buffer's fields (+0x50 to +0x6c) cannot be read
    TablesUnreadable,     // a per-level table cannot be read
    Levels,               // the level count is not 1
    Layers,               // the layer count is not 1
    BytesPerTexel,        // not 3 or 4 (0 is a compressed format)
    SizeDiffers,          // level 0 is not exactly the planned texture, or is smaller than the image
    Offsets,              // the first offset is not 0, or the last is not width * height * bpp
    Layout,               // the tables are not where the engine's allocator puts them
    NotWritable,          // the pixel range or the revision word cannot be written
};

// The refusal as a short lower-case token for the log (`buffer-levels`, ...); `none` for None.
const char* buffer_refusal_word(BufferRefusal r);

// Reads and checks the buffer of `holder` against `plan` and, when it is acceptable, makes `*out` hold the
// writable pixels and revision. Reads only; on any refusal `*out` is untouched and nothing was written.
BufferRefusal read_pixel_buffer(const EngineMemory& mem, const EngineWrite& write, uint32_t holder,
                                const BufferPlan& plan, PixelBuffer* out);

// The revision bump the engine's own fill does at its exit: a plain add of 1 (the renderer uploads again when it
// changes). One call per completed fill.
void bump_revision(const PixelBuffer& buffer);

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_MINIMAP_PIXEL_BUFFER_H

// modules/minimap/core/lightmap_cache.h
//
// Purpose: the unchanged-fill skip of the minimap fix (FIX-001 Recommended Design, part 5, and Decision item
//          6) as a portable unit built on the lightmap maths (lightmap.h): it keeps a copy of the height
//          bytes, the geometry, the nine light floats and the finished image, and on the next fill
//            - copies the cached image into the destination when nothing differs (about the cost of the copy,
//              not of a fill);
//            - re-renders only the texels that read a changed height when the geometry, light and size are
//              the same and some heights differ (the result is exactly the bytes a full render gives);
//            - renders everything otherwise (a first fill, a changed light, geometry, size or scale).
//          It includes no platform header and no standard library. The module DLLs have no heap, so the memory
//          comes from an allocator the shell injects (the cache never calls one it was not given), is taken in
//          one block, is bounded by the grid and the image size, and is returned by cache_shutdown. Every
//          failure is clean: nothing is written to the destination unless the whole image is there.
// Authors: Matt Modene (@mattmodene)
//
// Memory: one block of cache_bytes(a, b, sw, sh): a * b bytes of heights (the copy; one byte per vertex,
// 16 * (grid + 1) + 1 vertices a side, so 13.5 MB at 256 x 204 plots, not the "about 1 MB" FIX-001 part 5
// says), 3 * sw * sh bytes of image (RGB, packed), and the lightmap workspace (workspace_bytes(a), about 100
// bytes per vertex column). The destination may be any buffer of 3 or 4 bytes a texel and any stride,
// new on every call.
//
// Threads: none. A cache is used by one thread at a time (the engine's render thread calls the fill); nothing
// here locks, and two threads filling one cache, or a fill and a shutdown, race.

#ifndef CIV4CEF_MINIMAP_LIGHTMAP_CACHE_H
#define CIV4CEF_MINIMAP_LIGHTMAP_CACHE_H

#include <stddef.h>
#include <stdint.h>

#include "modules/minimap/core/lightmap.h"

namespace civ4cef {
namespace minimap {

// The memory the cache is given. `alloc` returns a block of at least `bytes` bytes (4-byte aligned, contents
// undefined) or null; `release` returns a block with the size it was taken with. The cache takes at most one
// block at a time.
struct Allocator {
    void* (*alloc)(void* context, size_t bytes);
    void (*release)(void* context, void* block, size_t bytes);
    void* context;
};

// What a fill did.
enum class FillStatus : uint32_t {
    Rendered = 0,   // the whole image was computed
    Partial,        // only the texels that read a changed height were computed
    Copied,         // nothing the image depends on had changed: the cached image was copied (no render)
    BadInputs,      // check_inputs refused (LightmapCache::refusal says why); nothing written
    BadHeights,     // no height array; nothing written
    BadImage,       // the size or the destination is unusable; nothing written
    OutOfMemory,    // the block could not be taken; nothing written, and the cache holds nothing
    BadAllocator,   // the allocator lacks `alloc` or `release`; nothing written, nothing taken
};

// Counters of the work done, for tests and the module's log (never read by the maths).
struct CacheStats {
    uint32_t renders;   // full renders
    uint32_t partials;  // partial renders
    uint32_t copies;    // fills answered from the cache with no render
    uint64_t texels;    // texels computed in all renders
};

// The state of one cache. Zeroed by cache_init; nothing in it needs a constructor.
struct LightmapCache {
    Allocator  alloc;
    uint8_t*   block;
    size_t     block_bytes;
    uint32_t   block_dims[4];  // a, b, sw, sh the block was taken for
    uint8_t*   heights;        // inside the block: a * b bytes
    uint8_t*   image;          // inside the block: sw * sh texels, 3 bytes each, packed
    Workspace  ws;
    Geometry   geom;           // what the cached image was computed from
    Light      light;
    uint32_t   sw, sh;
    bool       valid;          // the image and the copies describe one finished fill
    Refusal    refusal;        // the reason of the last fill: Refusal::None unless it ended in BadInputs
    CacheStats stats;
};

// Empties `*c` and gives it the allocator. No memory is taken yet.
void cache_init(LightmapCache* c, const Allocator& alloc);

// The size of the block a fill of these dimensions takes: heights + image + workspace, or 0 for dimensions the
// lightmap does not accept (a or b outside 2 to 8192, an image of no texels or of more than kMaxImageTexels).
size_t cache_bytes(uint32_t a, uint32_t b, uint32_t sw, uint32_t sh);

// Fills `dest` with the lightmap of the heights, geometry and light, as the whole image of sw by sh texels at
// the destination's top-left corner (bytes 0 to 2 of each texel; byte 3 of a 4-byte texel is never written),
// from the cache where it can. `heights` is g.a * g.b bytes. See FillStatus. On any status but the first
// three nothing is written to `dest`.
FillStatus cache_fill(LightmapCache* c, const Geometry& g, const Light& l, const uint8_t* heights, uint32_t sw,
                      uint32_t sh, const ImageView& dest);

// As cache_fill, but only the texels of `rect` (half-open, inside the image) are written to `dest`; the cache
// still holds and updates the whole image, so the next fill is as cheap as it would have been. An empty `rect`
// writes nothing. A `rect` outside the image is BadImage.
FillStatus cache_fill_rect(LightmapCache* c, const Geometry& g, const Light& l, const uint8_t* heights, uint32_t sw,
                           uint32_t sh, const ImageView& dest, const Rect& rect);

// Returns the memory and empties the cache; it can be filled again afterwards (the allocator is kept).
void cache_shutdown(LightmapCache* c);

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_MINIMAP_LIGHTMAP_CACHE_H

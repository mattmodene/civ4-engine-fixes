// modules/minimap/core/lightmap_cache.cpp
//
// Purpose: implementation of lightmap_cache.h. Portable, no platform header; the memory comes from the
//          injected allocator only.
// Authors: Matt Modene (@mattmodene)

#include "modules/minimap/core/lightmap_cache.h"

#include "vendor/loader/lib/fixkit/bytes.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace minimap {

namespace {

bool same_floats(const float* x, const float* y, unsigned n) {
    for (unsigned k = 0; k < n; ++k) {
        if (float_to_bits(x[k]) != float_to_bits(y[k])) {
            return false;
        }
    }
    return true;
}

// Bitwise, so a -0 against a +0 counts as a change (it costs a render, never a wrong image).
bool same_geometry(const Geometry& p, const Geometry& q) {
    const float pf[5] = {p.cell_x, p.cell_y, p.height_scale, p.origin_x, p.origin_y};
    const float qf[5] = {q.cell_x, q.cell_y, q.height_scale, q.origin_x, q.origin_y};
    return p.a == q.a && p.b == q.b && same_floats(pf, qf, 5);
}

bool same_light(const Light& p, const Light& q) {
    return same_floats(p.ambient, q.ambient, 3) && same_floats(p.diffuse, q.diffuse, 3) &&
           same_floats(p.direction, q.direction, 3);
}

size_t round_up4(size_t v) {
    return (v + 3u) & ~static_cast<size_t>(3u);
}

void drop_block(LightmapCache* c) {
    if (c->block != nullptr && c->alloc.release != nullptr) {   // cache_fill refuses a null release before taking a block
        c->alloc.release(c->alloc.context, c->block, c->block_bytes);
    }
    c->block = nullptr;
    c->block_bytes = 0;
    c->heights = nullptr;
    c->image = nullptr;
    c->ws = Workspace{};
    c->valid = false;
    for (unsigned k = 0; k < 4; ++k) {
        c->block_dims[k] = 0;
    }
}

// Copies the texels of `rect` of the packed image into the destination: whole row runs when the texel is 3 bytes,
// three bytes a texel when it is 4 (byte 3 stays as the destination had it). `rect` is inside the image.
void blit(const uint8_t* image, uint32_t sw, const ImageView& dest, const Rect& rect) {
    const size_t row_bytes = static_cast<size_t>(sw) * 3;
    const size_t run = static_cast<size_t>(rect.x1 - rect.x0) * 3;
    for (uint32_t y = rect.y0; y < rect.y1; ++y) {
        const uint8_t* s = image + static_cast<size_t>(y) * row_bytes + static_cast<size_t>(rect.x0) * 3;
        uint8_t* d = dest.base + static_cast<size_t>(y) * dest.stride + static_cast<size_t>(rect.x0) * dest.bpp;
        if (dest.bpp == 3) {
            copy_bytes(d, s, run);
        } else {
            for (uint32_t x = rect.x0; x < rect.x1; ++x) {
                d[0] = s[0];
                d[1] = s[1];
                d[2] = s[2];
                s += 3;
                d += 4;
            }
        }
    }
}

// The bounding box of the bytes that differ between two arrays of `w` by `h`, and the rows that differ
// copied from `fresh` into `kept`. False when nothing differs.
bool diff_and_update(const uint8_t* fresh, uint8_t* kept, uint32_t w, uint32_t h, uint32_t* x0, uint32_t* y0,
                     uint32_t* x1, uint32_t* y1) {
    bool any = false;
    for (uint32_t y = 0; y < h; ++y) {
        const uint8_t* f = fresh + static_cast<size_t>(y) * w;
        uint8_t* k = kept + static_cast<size_t>(y) * w;
        if (equal_bytes(f, k, w)) {
            continue;
        }
        uint32_t lo = 0;
        while (f[lo] == k[lo]) {
            ++lo;
        }
        uint32_t hi = w - 1;
        while (f[hi] == k[hi]) {
            --hi;
        }
        if (!any) {
            *x0 = lo;
            *x1 = hi;
            *y0 = y;
            any = true;
        } else {
            *x0 = lo < *x0 ? lo : *x0;
            *x1 = hi > *x1 ? hi : *x1;
        }
        *y1 = y;
        copy_bytes(k, f, w);
    }
    return any;
}

}  // namespace

void cache_init(LightmapCache* c, const Allocator& alloc) {
    *c = LightmapCache{};
    c->alloc = alloc;
}

size_t cache_bytes(uint32_t a, uint32_t b, uint32_t sw, uint32_t sh) {
    const size_t ws = workspace_bytes(a);
    if (ws == 0 || b < kMinVertices || b > kMaxVertices || sw == 0 || sh == 0 ||
        static_cast<uint64_t>(sw) * sh > kMaxImageTexels) {
        return 0;
    }
    const size_t heights = static_cast<size_t>(a) * b;
    const size_t image = static_cast<size_t>(sw) * sh * 3u;
    return round_up4(heights + image) + ws;
}

FillStatus cache_fill(LightmapCache* c, const Geometry& g, const Light& l, const uint8_t* heights, uint32_t sw,
                      uint32_t sh, const ImageView& dest) {
    const Rect all = {0, 0, sw, sh};
    return cache_fill_rect(c, g, l, heights, sw, sh, dest, all);
}

FillStatus cache_fill_rect(LightmapCache* c, const Geometry& g, const Light& l, const uint8_t* heights, uint32_t sw,
                           uint32_t sh, const ImageView& dest, const Rect& rect) {
    c->refusal = Refusal::None;
    if (c->alloc.alloc == nullptr || c->alloc.release == nullptr) {
        return FillStatus::BadAllocator;   // a block that could not be returned would leak: take none
    }
    const Refusal why = check_inputs(g, l);
    if (why != Refusal::None) {
        c->refusal = why;
        return FillStatus::BadInputs;
    }
    if (heights == nullptr) {
        return FillStatus::BadHeights;
    }
    const size_t need = cache_bytes(g.a, g.b, sw, sh);
    if (need == 0 || !view_fits(dest, sw, sh) || rect.x0 > rect.x1 || rect.y0 > rect.y1 || rect.x1 > sw ||
        rect.y1 > sh) {
        return FillStatus::BadImage;
    }
    const ImageView packed = {c->image, static_cast<size_t>(sw) * 3, 3, static_cast<size_t>(sw) * sh * 3u};

    if (c->valid && c->sw == sw && c->sh == sh && same_geometry(c->geom, g) && same_light(c->light, l)) {
        uint32_t x0 = 0, y0 = 0, x1 = 0, y1 = 0;
        const bool changed = diff_and_update(heights, c->heights, g.a, g.b, &x0, &y0, &x1, &y1);
        if (!changed) {
            blit(c->image, sw, dest, rect);
            ++c->stats.copies;
            return FillStatus::Copied;
        }
        const Rect r = touched_rect(g, sw, sh, x0, y0, x1, y1);
        if (r.x0 >= r.x1 || r.y0 >= r.y1) {
            // The changed heights are read by no texel (they lie past the last texel's reach).
            blit(c->image, sw, dest, rect);
            ++c->stats.copies;
            return FillStatus::Copied;
        }
        if (render(g, l, heights, sw, sh, &c->ws, packed, r) != RenderResult::Ok) {
            c->valid = false;   // cannot happen after the checks above; never leave a half-updated image trusted
            return FillStatus::BadImage;
        }
        blit(c->image, sw, dest, rect);
        ++c->stats.partials;
        c->stats.texels += static_cast<uint64_t>(r.x1 - r.x0) * (r.y1 - r.y0);
        return FillStatus::Partial;
    }

    // A full render: first fill, or the light, the geometry or the size changed.
    c->valid = false;
    const bool same_block = c->block != nullptr && c->block_bytes == need && c->block_dims[0] == g.a &&
                            c->block_dims[1] == g.b && c->block_dims[2] == sw && c->block_dims[3] == sh;
    if (!same_block) {
        drop_block(c);   // the old block goes first: the peak is one block, never two
        void* m = c->alloc.alloc(c->alloc.context, need);
        if (m == nullptr) {
            return FillStatus::OutOfMemory;
        }
        c->block = static_cast<uint8_t*>(m);
        c->block_bytes = need;
        c->block_dims[0] = g.a;
        c->block_dims[1] = g.b;
        c->block_dims[2] = sw;
        c->block_dims[3] = sh;
        const size_t hbytes = static_cast<size_t>(g.a) * g.b;
        const size_t ibytes = static_cast<size_t>(sw) * sh * 3u;
        c->heights = c->block;
        c->image = c->block + hbytes;
        const size_t ws_at = round_up4(hbytes + ibytes);
        if (!bind_workspace(&c->ws, c->block + ws_at, need - ws_at, g.a)) {
            drop_block(c);   // a block that is not 4-byte aligned: refuse, as for a failed allocation
            return FillStatus::OutOfMemory;
        }
    }
    const ImageView full = {c->image, static_cast<size_t>(sw) * 3, 3, static_cast<size_t>(sw) * sh * 3u};
    const Rect whole = {0, 0, sw, sh};
    if (render(g, l, heights, sw, sh, &c->ws, full, whole) != RenderResult::Ok) {
        return FillStatus::BadImage;
    }
    copy_bytes(c->heights, heights, static_cast<size_t>(g.a) * g.b);
    c->geom = g;
    c->light = l;
    c->sw = sw;
    c->sh = sh;
    c->valid = true;
    blit(c->image, sw, dest, rect);
    ++c->stats.renders;
    c->stats.texels += static_cast<uint64_t>(sw) * sh;
    return FillStatus::Rendered;
}

void cache_shutdown(LightmapCache* c) {
    drop_block(c);
    const Allocator keep = c->alloc;
    *c = LightmapCache{};
    c->alloc = keep;
}

}  // namespace minimap
}  // namespace civ4cef

// tests/minimap/test_lightmap_cache.cpp
//
// Purpose: native tests (host compiler, ASan and UBSan) of the unchanged-fill skip of the minimap fix
//          (modules/minimap/core/lightmap_cache.h; FIX-001 Recommended Design part 5 and Decision item 6):
//          identical inputs return the cached image byte for byte without a render (the cache's own counters
//          are the test seam); a changed light, geometry, size or scale forces a full render; a partial height
//          change gives exactly the bytes a full render gives, over fixed-seed random changes; the memory is
//          one block bounded by the grid and the image, taken from the injected allocator, returned on
//          shutdown and on a size change; an allocation that fails gives a clean refusal with the destination
//          untouched. The memory figure of the largest grid is checked against the planned size. Synthetic
//          fields only.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <algorithm>
#include <vector>

#include "modules/minimap/core/lightmap_cache.h"
#include "modules/minimap/core/size_policy.h"
#include "modules/minimap/core/takeover.h"
#include "tests/minimap/lightmap_oracle.h"
#include "tests/minimap/suite.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef;
using namespace civ4cef::minimap;
using namespace lmtest;

namespace {

// ---- a fake allocator: malloc underneath, with the books kept and a failure on demand

struct FakeAlloc {
    size_t   live = 0;          // bytes handed out and not yet returned
    size_t   peak = 0;
    unsigned allocs = 0;
    unsigned releases = 0;
    size_t   last_request = 0;
    int      fail_at = -1;      // the allocation (counting from 1) that returns null; -1 never
    bool     misalign = false;  // hand out an odd address (a block the workspace cannot be bound in)
    bool     bad_release = false;
};

void* fake_alloc(void* ctx, size_t bytes) {
    FakeAlloc* f = static_cast<FakeAlloc*>(ctx);
    ++f->allocs;
    f->last_request = bytes;
    if (f->fail_at >= 0 && static_cast<int>(f->allocs) == f->fail_at) {
        return nullptr;
    }
    // Exactly the request (one more for the odd address of a misaligned block): ASan sees any overrun.
    uint8_t* p = static_cast<uint8_t*>(malloc(bytes + (f->misalign ? 1 : 0)));
    if (p == nullptr) {
        return nullptr;
    }
    f->live += bytes;
    f->peak = std::max(f->peak, f->live);
    return f->misalign ? p + 1 : p;
}

void fake_release(void* ctx, void* block, size_t bytes) {
    FakeAlloc* f = static_cast<FakeAlloc*>(ctx);
    ++f->releases;
    if (bytes > f->live) {
        f->bad_release = true;
        return;
    }
    f->live -= bytes;
    uint8_t* p = static_cast<uint8_t*>(block);
    free(f->misalign ? p - 1 : p);
}

Allocator allocator_of(FakeAlloc* f) {
    return Allocator{&fake_alloc, &fake_release, f};
}

// ---- a destination buffer: poisoned, with a padded row and an optional fourth byte per texel

struct Dest {
    std::vector<uint8_t> buf;
    uint32_t sw, sh, bpp;
    size_t   stride;
    Dest(uint32_t w, uint32_t h, uint32_t bytes_per_texel, size_t pad = 0)
        : buf((static_cast<size_t>(w) * bytes_per_texel + pad) * h, 0xCD),
          sw(w), sh(h), bpp(bytes_per_texel), stride(static_cast<size_t>(w) * bytes_per_texel + pad) {}
    ImageView view() { return ImageView{buf.data(), stride, bpp, buf.size()}; }
    bool untouched() const {
        for (uint8_t b : buf) {
            if (b != 0xCD) {
                return false;
            }
        }
        return true;
    }
    // Bytes 0 to 2 of every texel equal `rgb`; byte 3 and the padding still hold the poison.
    bool holds(const std::vector<uint8_t>& rgb) const {
        for (uint32_t y = 0; y < sh; ++y) {
            for (uint32_t x = 0; x < sw; ++x) {
                const uint8_t* t = &buf[y * stride + static_cast<size_t>(x) * bpp];
                if (memcmp(t, &rgb[(static_cast<size_t>(y) * sw + x) * 3], 3) != 0 || (bpp == 4 && t[3] != 0xCD)) {
                    return false;
                }
            }
            for (size_t p = static_cast<size_t>(sw) * bpp; p < stride; ++p) {
                if (buf[y * stride + p] != 0xCD) {
                    return false;
                }
            }
        }
        return true;
    }
};

struct Fixture {
    FakeAlloc      fa;
    LightmapCache  cache;
    Fixture() : fa(), cache() { cache_init(&cache, allocator_of(&fa)); }
    ~Fixture() { cache_shutdown(&cache); }
};

// A view's four members, for a table of wrong ones.
struct ViewCase {
    uint8_t* base;
    size_t   stride;
    uint32_t bpp;
    size_t   bytes;
};

// ---- the cases

void test_identical_inputs_copy_the_cached_image_without_a_render() {
    Fixture fx;
    const Geometry g = make_geom(41, 33, 11.25f, 11.25f, 1.0f);
    const Light l = slanted_light();
    const std::vector<uint8_t> h = field_patchy(41, 33, 7);
    const uint32_t sw = 130, sh = 100;
    const std::vector<uint8_t> want = render_rgb(g, l, h, sw, sh);

    Dest first(sw, sh, 4);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, first.view()) == FillStatus::Rendered);
    TK_CHECK(first.holds(want));
    TK_CHECK_EQ(fx.cache.stats.renders, 1u);
    const uint64_t texels_after_first = fx.cache.stats.texels;
    TK_CHECK_EQ(texels_after_first, static_cast<uint64_t>(sw) * sh);

    // The second fill goes to another buffer (a new texture, another stride, three-byte texels) and is a copy.
    Dest second(sw, sh, 3, 24);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, second.view()) == FillStatus::Copied);
    TK_CHECK(second.holds(want));
    TK_CHECK_EQ(fx.cache.stats.renders, 1u);       // no render
    TK_CHECK_EQ(fx.cache.stats.partials, 0u);
    TK_CHECK_EQ(fx.cache.stats.copies, 1u);
    TK_CHECK_EQ(fx.cache.stats.texels, texels_after_first);   // not one texel computed
    // And again, into four-byte texels, with the alpha left alone.
    Dest third(sw, sh, 4, 8);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, third.view()) == FillStatus::Copied);
    TK_CHECK(third.holds(want));
    TK_CHECK_EQ(fx.cache.stats.copies, 2u);
    TK_CHECK_EQ(fx.fa.allocs, 1u);                 // one block for all of it
}

// Each of the nine light floats, on its own, forces a render (a one-bit change is a change).
void test_a_changed_light_forces_a_full_render() {
    Fixture fx;
    const Geometry g = make_geom(17, 13, 11.25f, 11.25f, 1.0f);
    Light l = slanted_light();
    const std::vector<uint8_t> h = field_patchy(17, 13, 3);
    const uint32_t sw = 40, sh = 30;
    Dest d(sw, sh, 4);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, d.view()) == FillStatus::Rendered);
    uint32_t renders = 1;
    float* const fields[9] = {&l.ambient[0], &l.ambient[1], &l.ambient[2], &l.diffuse[0], &l.diffuse[1],
                              &l.diffuse[2], &l.direction[0], &l.direction[1], &l.direction[2]};
    for (float* f : fields) {
        const float old = *f;
        *f = old + 0.01f;
        Dest dd(sw, sh, 4);
        TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, dd.view()) == FillStatus::Rendered);
        ++renders;
        TK_CHECK_EQ(fx.cache.stats.renders, renders);
        TK_CHECK(dd.holds(render_rgb(g, l, h, sw, sh)));
        *f = old;
        Dest back(sw, sh, 4);
        TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, back.view()) == FillStatus::Rendered);
        ++renders;
    }
    TK_CHECK_EQ(fx.cache.stats.copies, 0u);
    TK_CHECK_EQ(fx.cache.stats.partials, 0u);
    TK_CHECK_EQ(fx.fa.allocs, 1u);   // the same size: the block is kept
}

void test_a_changed_geometry_size_or_scale_forces_a_full_render() {
    Fixture fx;
    const Light l = slanted_light();
    Geometry g = make_geom(17, 13, 11.25f, 11.25f, 1.0f);
    const std::vector<uint8_t> h = field_patchy(17, 13, 5);
    uint32_t sw = 40, sh = 30;
    Dest d0(sw, sh, 3);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, d0.view()) == FillStatus::Rendered);
    // The height scale, a cell size and the origin each change the image.
    {
        Geometry g2 = g;
        g2.height_scale = 0.5f;
        Dest d(sw, sh, 3);
        TK_CHECK(cache_fill(&fx.cache, g2, l, h.data(), sw, sh, d.view()) == FillStatus::Rendered);
        TK_CHECK(d.holds(render_rgb(g2, l, h, sw, sh)));
        Geometry g3 = g2;
        g3.cell_x = 12.0f;
        g3.origin_x = static_cast<float>(g3.a - 1) * g3.cell_x * -0.5f;
        Dest e(sw, sh, 3);
        TK_CHECK(cache_fill(&fx.cache, g3, l, h.data(), sw, sh, e.view()) == FillStatus::Rendered);
        TK_CHECK(e.holds(render_rgb(g3, l, h, sw, sh)));
        Geometry g4 = g3;
        g4.origin_y += 1.0f;   // within a cell of the corner: accepted, and a change
        Dest f(sw, sh, 3);
        TK_CHECK(cache_fill(&fx.cache, g4, l, h.data(), sw, sh, f.view()) == FillStatus::Rendered);
        TK_CHECK(f.holds(render_rgb(g4, l, h, sw, sh)));
    }
    TK_CHECK_EQ(fx.cache.stats.renders, 4u);
    // The same grid at another scale (a different image size) renders again, in a new block.
    sw = 80;
    sh = 60;
    Dest big(sw, sh, 4);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, big.view()) == FillStatus::Rendered);
    TK_CHECK(big.holds(render_rgb(g, l, h, sw, sh)));
    TK_CHECK_EQ(fx.cache.stats.renders, 5u);
    TK_CHECK_EQ(fx.fa.allocs, 2u);
    TK_CHECK_EQ(fx.fa.live, cache_bytes(17, 13, 80, 60));
    // A different vertex count (another map) too, with other heights.
    g = make_geom(21, 11, 11.25f, 11.25f, 1.0f);
    const std::vector<uint8_t> h2 = field_patchy(21, 11, 6);
    Dest other(sw, sh, 4);
    TK_CHECK(cache_fill(&fx.cache, g, l, h2.data(), sw, sh, other.view()) == FillStatus::Rendered);
    TK_CHECK(other.holds(render_rgb(g, l, h2, sw, sh)));
    TK_CHECK_EQ(fx.cache.stats.renders, 6u);
    TK_CHECK_EQ(fx.fa.allocs, 3u);
    TK_CHECK_EQ(fx.fa.live, cache_bytes(21, 11, 80, 60));   // the old block was returned
    // A taller image only (the aspect of the image is the caller's).
    Dest tall(80, 90, 3);
    TK_CHECK(cache_fill(&fx.cache, g, l, h2.data(), 80, 90, tall.view()) == FillStatus::Rendered);
    TK_CHECK(tall.holds(render_rgb(g, l, h2, 80, 90)));
    TK_CHECK(!fx.fa.bad_release);
}

// A partial height change gives the bytes a full render gives. Over fixed-seed random changes of every shape
// (one height, a few scattered, a cluster, a row, a column, a block, a corner, none), each applied to the
// state the last one left, so the copies carry through.
void test_a_partial_change_equals_a_full_render() {
    Fixture fx;
    const uint32_t a = 47, b = 39, sw = 150, sh = 120;
    const Geometry g = make_geom(a, b, 11.25f, 11.25f, 1.0f);
    const Light l = slanted_light();
    std::vector<uint8_t> h = field_patchy(a, b, 11);
    Dest d0(sw, sh, 4);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, d0.view()) == FillStatus::Rendered);
    Rng rng(20261201);
    unsigned partial = 0, copied = 0;
    uint64_t partial_texels = 0;
    for (unsigned round = 0; round < 80; ++round) {
        const unsigned shape = rng.next() % 8u;
        const uint32_t x0 = rng.next() % a, y0 = rng.next() % b;
        const uint8_t v = static_cast<uint8_t>(rng.next() & 255u);
        switch (shape) {
            case 0: h[y0 * a + x0] = v; break;                                                // one height
            case 1:
                for (unsigned k = 0; k < 4; ++k) {                                          // a few, scattered
                    h[(rng.next() % b) * a + rng.next() % a] = static_cast<uint8_t>(rng.next() & 255u);
                }
                break;
            case 2:
                for (uint32_t y = y0; y < std::min(b, y0 + 3); ++y) {                        // a small cluster
                    for (uint32_t x = x0; x < std::min(a, x0 + 3); ++x) {
                        h[y * a + x] = v;
                    }
                }
                break;
            case 3:
                for (uint32_t x = 0; x < a; ++x) {                                         // a whole row
                    h[y0 * a + x] = v;
                }
                break;
            case 4:
                for (uint32_t y = 0; y < b; ++y) {                                         // a whole column
                    h[y * a + x0] = v;
                }
                break;
            case 5:
                for (uint32_t y = y0; y < std::min(b, y0 + 12); ++y) {                       // a block
                    for (uint32_t x = x0; x < std::min(a, x0 + 15); ++x) {
                        h[y * a + x] = static_cast<uint8_t>(rng.next() & 255u);
                    }
                }
                break;
            case 6: {                                                                        // a corner
                const uint32_t cx = (rng.next() & 1u) ? a - 1 : 0, cy = (rng.next() & 1u) ? b - 1 : 0;
                h[cy * a + cx] = v;
                break;
            }
            default: break;                                                                  // no change
        }
        const CacheStats before = fx.cache.stats;
        Dest d(sw, sh, (round & 1u) ? 4 : 3, (round % 3u) * 4);
        const FillStatus st = cache_fill(&fx.cache, g, l, h.data(), sw, sh, d.view());
        TK_CHECK(st == FillStatus::Partial || st == FillStatus::Copied);
        TK_CHECK(d.holds(render_rgb(g, l, h, sw, sh)));
        TK_CHECK_EQ(fx.cache.stats.renders, before.renders);   // never a full render
        if (st == FillStatus::Partial) {
            ++partial;
            partial_texels += fx.cache.stats.texels - before.texels;
            TK_CHECK_EQ(fx.cache.stats.partials, before.partials + 1);
            TK_CHECK(fx.cache.stats.texels - before.texels <= static_cast<uint64_t>(sw) * sh);
        } else {
            ++copied;
            TK_CHECK_EQ(fx.cache.stats.texels, before.texels);
        }
    }
    TK_CHECK(partial > 20 && copied >= 1);   // the sweep took both paths
    // The partial renders cost well under the whole image each, on average.
    TK_CHECK(partial_texels / partial < static_cast<uint64_t>(sw) * sh);
}

// One height changed renders only the texels that read it: a small share of the image, found by the counters.
void test_a_single_height_renders_only_its_neighbourhood() {
    Fixture fx;
    const uint32_t a = 129, b = 97, sw = 400, sh = 300;
    const Geometry g = make_geom(a, b, 11.25f, 11.25f, 1.0f);
    const Light l = slanted_light();
    std::vector<uint8_t> h = field_patchy(a, b, 2);
    Dest d0(sw, sh, 4);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, d0.view()) == FillStatus::Rendered);
    h[40 * a + 60] ^= 0x55;
    Dest d(sw, sh, 4);
    const uint64_t before = fx.cache.stats.texels;
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, d.view()) == FillStatus::Partial);
    const uint64_t drawn = fx.cache.stats.texels - before;
    TK_CHECK(drawn > 0 && drawn * 100 < static_cast<uint64_t>(sw) * sh);   // under one percent of the image
    TK_CHECK(d.holds(render_rgb(g, l, h, sw, sh)));
}

// A change no texel reads is a copy (the heights are still taken, so a later fill is judged against them).
void test_a_change_no_texel_reads_is_a_copy_and_is_remembered() {
    Fixture fx;
    const uint32_t a = 65, b = 65;
    const Geometry g = make_geom(a, b, 11.25f, 11.25f, 1.0f);
    const Light l = slanted_light();
    std::vector<uint8_t> h = field_patchy(a, b, 8);
    const uint32_t sw = 3, sh = 3;   // so coarse that the last vertex column and row are past every texel's reach
    Dest d0(sw, sh, 3);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, d0.view()) == FillStatus::Rendered);
    h[(b - 1) * a + (a - 1)] ^= 0xFF;
    Dest d(sw, sh, 3);
    const FillStatus st = cache_fill(&fx.cache, g, l, h.data(), sw, sh, d.view());
    TK_CHECK(st == FillStatus::Copied);
    TK_CHECK(d.holds(render_rgb(g, l, h, sw, sh)));
    // The same heights again are now unchanged; the old ones are a change again.
    Dest again(sw, sh, 3);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, again.view()) == FillStatus::Copied);
    h[(b - 1) * a + (a - 1)] ^= 0xFF;
    Dest back(sw, sh, 3);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, back.view()) == FillStatus::Copied);
    TK_CHECK(back.holds(render_rgb(g, l, h, sw, sh)));
    TK_CHECK_EQ(fx.cache.stats.renders, 1u);
}

// ---- memory

void test_the_cache_is_one_block_bounded_by_the_grid_and_freed_on_shutdown() {
    FakeAlloc fa;
    LightmapCache c;
    cache_init(&c, allocator_of(&fa));
    TK_CHECK_EQ(fa.allocs, 0u);   // init takes nothing
    const uint32_t a = 33, b = 25, sw = 90, sh = 70;
    const Geometry g = make_geom(a, b, 11.25f, 11.25f, 1.0f);
    const std::vector<uint8_t> h = field_patchy(a, b, 4);
    Dest d(sw, sh, 4);
    TK_CHECK(cache_fill(&c, g, slanted_light(), h.data(), sw, sh, d.view()) == FillStatus::Rendered);
    TK_CHECK_EQ(fa.allocs, 1u);
    TK_CHECK_EQ(fa.live, cache_bytes(a, b, sw, sh));
    TK_CHECK_EQ(fa.last_request, cache_bytes(a, b, sw, sh));
    // The block holds the heights, the packed image and a workspace, and nothing that grows with the map beyond.
    TK_CHECK(cache_bytes(a, b, sw, sh) >= static_cast<size_t>(a) * b + static_cast<size_t>(sw) * sh * 3);
    TK_CHECK(cache_bytes(a, b, sw, sh) <=
             static_cast<size_t>(a) * b + static_cast<size_t>(sw) * sh * 3 + 3 + workspace_bytes(a));
    cache_shutdown(&c);
    TK_CHECK_EQ(fa.live, 0u);
    TK_CHECK_EQ(fa.releases, 1u);
    TK_CHECK(c.block == nullptr && !c.valid);
    cache_shutdown(&c);   // twice is harmless
    TK_CHECK_EQ(fa.releases, 1u);
    // After a shutdown the cache fills again from nothing.
    Dest d2(sw, sh, 3);
    TK_CHECK(cache_fill(&c, g, slanted_light(), h.data(), sw, sh, d2.view()) == FillStatus::Rendered);
    TK_CHECK_EQ(fa.allocs, 2u);
    TK_CHECK(d2.holds(render_rgb(g, slanted_light(), h, sw, sh)));
    cache_shutdown(&c);
    TK_CHECK_EQ(fa.live, 0u);
    TK_CHECK(!fa.bad_release);
}

void test_a_size_change_returns_the_old_block_before_taking_the_new() {
    FakeAlloc fa;
    LightmapCache c;
    cache_init(&c, allocator_of(&fa));
    const Light l = slanted_light();
    const Geometry g = make_geom(33, 25, 11.25f, 11.25f, 1.0f);
    const std::vector<uint8_t> h = field_patchy(33, 25, 9);
    Dest d1(50, 40, 3), d2(120, 100, 3), d3(50, 40, 3);
    TK_CHECK(cache_fill(&c, g, l, h.data(), 50, 40, d1.view()) == FillStatus::Rendered);
    TK_CHECK(cache_fill(&c, g, l, h.data(), 120, 100, d2.view()) == FillStatus::Rendered);
    TK_CHECK(cache_fill(&c, g, l, h.data(), 50, 40, d3.view()) == FillStatus::Rendered);
    TK_CHECK_EQ(fa.allocs, 3u);
    TK_CHECK_EQ(fa.releases, 2u);
    // The peak is the largest block, never two at once.
    TK_CHECK_EQ(fa.peak, cache_bytes(33, 25, 120, 100));
    TK_CHECK_EQ(fa.live, cache_bytes(33, 25, 50, 40));
    cache_shutdown(&c);
    TK_CHECK_EQ(fa.live, 0u);
}

// The memory figure of the largest grid FIX-001 part 5 names (256 x 204 plots, 52,224 of them): the engine's
// terrain has 16 * (grid + 1) + 1 vertices a side, so 4113 by 3281, and the height copy is one byte a vertex:
// 13,494,753 bytes. FIX-001 part 5 says "about 1 MB at 52,000 plots", which is not that figure (it is a plot
// count's worth, not a vertex count's: 16 x 16 times as many); the test pins the planned size, not the prose.
// The size policy's plan for it is 8 texels a plot, 2048 by 1632.
void test_the_memory_figure_of_the_largest_grid_is_the_planned_size() {
    const uint32_t gw = 256, gh = 204;
    const uint32_t a = 16 * (gw + 1) + 1, b = 16 * (gh + 1) + 1;
    TK_CHECK_EQ(a, 4113u);
    TK_CHECK_EQ(b, 3281u);
    DeviceCaps caps = {2048, 2048, 0};
    const DeviceView dev = {[](void* c, DeviceCaps* out) { *out = *static_cast<DeviceCaps*>(c); return true; }, &caps};
    SizePlan plan = {};
    TK_CHECK(plan_texture(gw, gh, 10, dev, &plan));
    TK_CHECK_EQ(plan.scale, 8u);
    TK_CHECK_EQ(plan.image_w, 2048u);
    TK_CHECK_EQ(plan.image_h, 1632u);

    // What the cache plans: heights 13,494,753, the packed image 3 * 2048 * 1632 = 10,027,008, and the workspace.
    const size_t heights = 13494753u, image = 10027008u;
    TK_CHECK_EQ(static_cast<size_t>(a) * b, heights);
    TK_CHECK_EQ(static_cast<size_t>(plan.image_w) * plan.image_h * 3, image);
    const size_t planned = cache_bytes(a, b, plan.image_w, plan.image_h);
    TK_CHECK(planned >= heights + image);
    TK_CHECK(planned <= heights + image + 3 + workspace_bytes(a));
    TK_CHECK(workspace_bytes(a) < 1024u * 1024u);   // a workspace, not another copy of the grid
    TK_CHECK(planned < 24u * 1000u * 1000u);        // 23.5 MB in all

    // And the cache takes exactly that from its allocator.
    FakeAlloc fa;
    LightmapCache c;
    cache_init(&c, allocator_of(&fa));
    const Geometry g = make_geom(a, b, 11.25f, 11.25f, 1.0f);
    const std::vector<uint8_t> h = field_patchy(a, b, 1);
    Dest d(plan.image_w, plan.image_h, 4);
    TK_CHECK(cache_fill(&c, g, slanted_light(), h.data(), plan.image_w, plan.image_h, d.view()) == FillStatus::Rendered);
    TK_CHECK_EQ(fa.last_request, planned);
    TK_CHECK_EQ(fa.live, planned);
    TK_CHECK_EQ(fa.allocs, 1u);
    // The second fill of the same inputs copies the cached image and takes nothing more.
    Dest d2(plan.image_w, plan.image_h, 4);
    TK_CHECK(cache_fill(&c, g, slanted_light(), h.data(), plan.image_w, plan.image_h, d2.view()) == FillStatus::Copied);
    TK_CHECK_EQ(fa.allocs, 1u);
    TK_CHECK(memcmp(d.buf.data(), d2.buf.data(), d.buf.size()) == 0);
    cache_shutdown(&c);
    TK_CHECK_EQ(fa.live, 0u);
}

void test_cache_bytes_refuses_what_the_lightmap_does_not_accept() {
    TK_CHECK_EQ(cache_bytes(1, 5, 10, 10), 0u);
    TK_CHECK_EQ(cache_bytes(8193, 5, 10, 10), 0u);
    TK_CHECK_EQ(cache_bytes(5, 1, 10, 10), 0u);
    TK_CHECK_EQ(cache_bytes(5, 8193, 10, 10), 0u);
    TK_CHECK_EQ(cache_bytes(5, 5, 0, 10), 0u);
    TK_CHECK_EQ(cache_bytes(5, 5, 10, 0), 0u);
    TK_CHECK_EQ(cache_bytes(5, 5, 4097, 4096), 0u);   // over the size policy's ceiling in texels
    TK_CHECK(cache_bytes(5, 5, 4096, 4096) > 0u);     // exactly the ceiling (a 4096 x 4096 texture of 64 MiB)
}

// ---- failures are clean

void test_an_allocation_that_fails_is_a_clean_refusal_with_nothing_written() {
    FakeAlloc fa;
    fa.fail_at = 1;
    LightmapCache c;
    cache_init(&c, allocator_of(&fa));
    const Geometry g = make_geom(17, 13, 11.25f, 11.25f, 1.0f);
    const Light l = slanted_light();
    const std::vector<uint8_t> h = field_patchy(17, 13, 3);
    Dest d(40, 30, 4);
    TK_CHECK(cache_fill(&c, g, l, h.data(), 40, 30, d.view()) == FillStatus::OutOfMemory);
    TK_CHECK(d.untouched());   // no partial image
    TK_CHECK(!c.valid && c.block == nullptr);
    TK_CHECK_EQ(fa.live, 0u);
    // It recovers: the next allocation succeeds and the fill is whole.
    Dest d2(40, 30, 4);
    TK_CHECK(cache_fill(&c, g, l, h.data(), 40, 30, d2.view()) == FillStatus::Rendered);
    TK_CHECK(d2.holds(render_rgb(g, l, h, 40, 30)));
    // A size change whose allocation fails: the old block is gone, the destination untouched, the cache empty.
    fa.fail_at = static_cast<int>(fa.allocs) + 1;
    Dest d3(60, 45, 4);
    TK_CHECK(cache_fill(&c, g, l, h.data(), 60, 45, d3.view()) == FillStatus::OutOfMemory);
    TK_CHECK(d3.untouched());
    TK_CHECK(!c.valid && c.block == nullptr);
    TK_CHECK_EQ(fa.live, 0u);
    // And what it was is not served as the new image: the old size now renders afresh.
    fa.fail_at = -1;
    Dest d4(40, 30, 4);
    TK_CHECK(cache_fill(&c, g, l, h.data(), 40, 30, d4.view()) == FillStatus::Rendered);
    TK_CHECK(d4.holds(render_rgb(g, l, h, 40, 30)));
    cache_shutdown(&c);
    TK_CHECK_EQ(fa.live, 0u);
    TK_CHECK(!fa.bad_release);
}

void test_a_block_the_workspace_cannot_be_bound_in_is_refused_and_returned() {
    FakeAlloc fa;
    fa.misalign = true;
    LightmapCache c;
    cache_init(&c, allocator_of(&fa));
    const Geometry g = make_geom(9, 9, 2.0f, 2.0f, 0.5f);
    const std::vector<uint8_t> h = field_flat(9, 9, 5);
    Dest d(20, 20, 3);
    TK_CHECK(cache_fill(&c, g, make_light(), h.data(), 20, 20, d.view()) == FillStatus::OutOfMemory);
    TK_CHECK(d.untouched());
    TK_CHECK_EQ(fa.live, 0u);
    TK_CHECK_EQ(fa.allocs, fa.releases);
    TK_CHECK(c.block == nullptr && !c.valid);
    // No allocator at all is refused as such, before any block is wanted (review F13).
    LightmapCache none;
    cache_init(&none, Allocator{nullptr, nullptr, nullptr});
    TK_CHECK(cache_fill(&none, g, make_light(), h.data(), 20, 20, d.view()) == FillStatus::BadAllocator);
    TK_CHECK(d.untouched());
    cache_shutdown(&none);
}

void test_refusals_write_nothing_and_keep_the_cache() {
    Fixture fx;
    const Geometry g = make_geom(17, 13, 11.25f, 11.25f, 1.0f);
    const Light l = slanted_light();
    const std::vector<uint8_t> h = field_patchy(17, 13, 3);
    const uint32_t sw = 40, sh = 30;
    Dest d(sw, sh, 4);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, d.view()) == FillStatus::Rendered);
    const std::vector<uint8_t> want = render_rgb(g, l, h, sw, sh);

    Dest bad(sw, sh, 4);
    Geometry g0 = g;
    g0.cell_y = 0.0f;
    TK_CHECK(cache_fill(&fx.cache, g0, l, h.data(), sw, sh, bad.view()) == FillStatus::BadInputs);
    TK_CHECK(fx.cache.refusal == Refusal::CellSize);
    Light l0 = l;
    l0.direction[2] = -3.0f;
    TK_CHECK(cache_fill(&fx.cache, g, l0, h.data(), sw, sh, bad.view()) == FillStatus::BadInputs);
    TK_CHECK(fx.cache.refusal == Refusal::SunDirection);
    TK_CHECK(cache_fill(&fx.cache, g, l, nullptr, sw, sh, bad.view()) == FillStatus::BadHeights);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), 0, sh, bad.view()) == FillStatus::BadImage);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, 0, bad.view()) == FillStatus::BadImage);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), 4097, 4096, bad.view()) == FillStatus::BadImage);
    const ImageView null_base = {nullptr, sw * 4u, 4, bad.buf.size()};
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, null_base) == FillStatus::BadImage);
    const ImageView bpp2 = {bad.buf.data(), sw * 4u, 2, bad.buf.size()};
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, bpp2) == FillStatus::BadImage);
    const ImageView narrow = {bad.buf.data(), sw * 4u - 1, 4, bad.buf.size()};
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, narrow) == FillStatus::BadImage);
    TK_CHECK(bad.untouched());
    // None of that disturbed what is cached: the next fill of the original inputs is still a copy.
    Dest again(sw, sh, 4);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, again.view()) == FillStatus::Copied);
    TK_CHECK(again.holds(want));
    TK_CHECK_EQ(fx.cache.stats.renders, 1u);
}

// A destination view that does not hold the image is refused whole (review F4): one byte short, a bad length,
// a stride that would wrap; an exactly-sized buffer is filled, and ASan sees any write past its end.
void test_a_destination_shorter_than_its_image_is_refused_and_an_exact_one_is_filled() {
    Fixture fx;
    const Geometry g = make_geom(17, 13, 11.25f, 11.25f, 1.0f);
    const Light l = slanted_light();
    const std::vector<uint8_t> h = field_patchy(17, 13, 3);
    const uint32_t sw = 40, sh = 30, bpp = 4;
    const size_t stride = static_cast<size_t>(sw) * bpp + 8;
    const size_t need = static_cast<size_t>(sh - 1) * stride + static_cast<size_t>(sw) * bpp;
    {
        std::vector<uint8_t> shortbuf(need - 1, 0xCD);
        const ImageView v = {shortbuf.data(), stride, bpp, shortbuf.size()};
        TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, v) == FillStatus::BadImage);
        for (uint8_t b : shortbuf) {
            TK_CHECK_EQ(b, 0xCDu);
        }
    }
    std::vector<uint8_t> exact(need, 0xCD);
    const ViewCase wrong[] = {{exact.data(), stride, bpp, need - 1}, {exact.data(), stride, bpp, 0},
                              {exact.data(), ~static_cast<size_t>(0), bpp, need}, {exact.data(), stride * 2, bpp, need}};
    for (const ViewCase& c : wrong) {
        const ImageView v = {c.base, c.stride, c.bpp, c.bytes};
        TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, v) == FillStatus::BadImage);
    }
    for (uint8_t b : exact) {
        TK_CHECK_EQ(b, 0xCDu);
    }
    const ImageView ok = {exact.data(), stride, bpp, exact.size()};
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, ok) == FillStatus::Rendered);
    const std::vector<uint8_t> want = render_rgb(g, l, h, sw, sh);
    for (uint32_t y = 0; y < sh; ++y) {
        for (uint32_t x = 0; x < sw; ++x) {
            TK_CHECK(memcmp(&exact[y * stride + static_cast<size_t>(x) * bpp], &want[(static_cast<size_t>(y) * sw + x) * 3], 3) == 0);
        }
    }
}

// The refusal member describes the last fill only (review F12), and an allocator that cannot return a block is
// refused before it takes one (review F13).
void test_the_refusal_is_cleared_by_the_next_fill_and_an_allocator_without_release_is_refused() {
    Fixture fx;
    const Geometry g = make_geom(17, 13, 11.25f, 11.25f, 1.0f);
    const Light l = slanted_light();
    const std::vector<uint8_t> h = field_patchy(17, 13, 3);
    Dest d(40, 30, 4);
    Geometry g0 = g;
    g0.cell_y = 0.0f;
    TK_CHECK(cache_fill(&fx.cache, g0, l, h.data(), 40, 30, d.view()) == FillStatus::BadInputs);
    TK_CHECK(fx.cache.refusal == Refusal::CellSize);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), 40, 30, d.view()) == FillStatus::Rendered);
    TK_CHECK(fx.cache.refusal == Refusal::None);

    FakeAlloc fa;
    for (int missing = 0; missing < 2; ++missing) {
        Allocator a = allocator_of(&fa);
        if (missing == 0) {
            a.release = nullptr;
        } else {
            a.alloc = nullptr;
        }
        LightmapCache c;
        cache_init(&c, a);
        Dest e(40, 30, 4);
        TK_CHECK(cache_fill(&c, g, l, h.data(), 40, 30, e.view()) == FillStatus::BadAllocator);
        TK_CHECK(e.untouched());
        TK_CHECK_EQ(fa.allocs, 0u);   // nothing was taken that could not be returned
        TK_CHECK(c.block == nullptr);
    }
}

// A rectangle that leaves the image, or is backwards, is refused at the cache whatever the caller did: the
// destination is untouched and the cache keeps nothing from the refused call (cpp-tester, mutation survivors of
// 2026-12-01: both bounds were unchecked by any test). A rectangle that is exactly the image is accepted.
void test_a_fill_rectangle_outside_the_image_or_backwards_is_refused_and_writes_nothing() {
    const Geometry g = make_geom(17, 13, 11.25f, 11.25f, 1.0f);
    const Light l = slanted_light();
    const std::vector<uint8_t> h = field_patchy(17, 13, 3);
    const uint32_t sw = 40, sh = 30;
    const Rect bad[] = {{0, 0, sw + 1, sh}, {0, 0, sw, sh + 1}, {0, 0, sw + 1, sh + 1}, {5, 0, 4, sh}, {0, 5, sw, 4},
                        {sw + 1, 0, sw + 2, sh}, {0, sh + 1, sw, sh + 2}};
    for (const Rect& r : bad) {
        Fixture fx;
        Dest d(sw, sh, 4);
        TK_CHECK(cache_fill_rect(&fx.cache, g, l, h.data(), sw, sh, d.view(), r) == FillStatus::BadImage);
        TK_CHECK(d.untouched());
        TK_CHECK(!fx.cache.valid);
    }
    Fixture fx;
    Dest d(sw, sh, 4);
    const Rect whole = {0, 0, sw, sh};
    TK_CHECK(cache_fill_rect(&fx.cache, g, l, h.data(), sw, sh, d.view(), whole) == FillStatus::Rendered);
    TK_CHECK(d.holds(render_rgb(g, l, h, sw, sh)));
}

// A copy of a sub-rectangle into a destination of three bytes a texel (one whole-run copy a row) writes exactly the rectangle:
// not a byte left of it or right of it, whatever the rectangle's left edge.
void test_a_partial_copy_into_a_three_byte_destination_writes_exactly_the_rectangle() {
    const Geometry g = make_geom(17, 13, 11.25f, 11.25f, 1.0f);
    const Light l = slanted_light();
    const std::vector<uint8_t> h = field_patchy(17, 13, 3);
    const uint32_t sw = 40, sh = 30;
    Fixture fx;
    Dest first(sw, sh, 3);
    TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, first.view()) == FillStatus::Rendered);
    const std::vector<uint8_t> want = render_rgb(g, l, h, sw, sh);
    TK_CHECK(first.holds(want));
    const Rect rects[] = {{10, 5, 30, 25}, {1, 0, 2, 30}, {0, 0, 7, 3}, {33, 27, 40, 30}};
    for (const Rect& r : rects) {
        Dest d(sw, sh, 3);
        TK_CHECK(cache_fill_rect(&fx.cache, g, l, h.data(), sw, sh, d.view(), r) == FillStatus::Copied);
        for (uint32_t y = 0; y < sh; ++y) {
            for (uint32_t x = 0; x < sw; ++x) {
                const uint8_t* t = &d.buf[y * d.stride + static_cast<size_t>(x) * 3];
                const bool inside = x >= r.x0 && x < r.x1 && y >= r.y0 && y < r.y1;
                if (inside) {
                    TK_CHECK(memcmp(t, &want[(static_cast<size_t>(y) * sw + x) * 3], 3) == 0);
                } else {
                    TK_CHECK(t[0] == 0xCD && t[1] == 0xCD && t[2] == 0xCD);
                }
            }
        }
    }
}

// FIX-001 ledger row 23 (the partial path): a fill of a plot rectangle after the heights changed is a PARTIAL render, and it
// writes only the texels of its rectangle (texel_rect of the plot rectangle), every one of them the byte the same region of a
// full render of the new heights holds, at the same (x, y): a swapped or flipped sub-rectangle would differ. The changed
// heights are both inside the rectangle and far outside it; the texels outside the rectangle keep the destination's poison
// (every byte, including byte 3 and the row padding), while the cache's own image is brought up to date whole, so the next
// whole fill is a copy that equals a full render. The expected image is the lightmap oracle's, and a second, fresh cache's
// full render is the second witness. Wide-short, tall-narrow, corner and one-texel-thick rectangles, on 3- and 4-byte texels.
void test_a_partial_render_of_a_sub_rectangle_writes_only_it_and_matches_the_same_region_of_a_full_render() {
    const uint32_t a = 47, b = 39, sw = 150, sh = 120;
    const Geometry g = make_geom(a, b, 11.25f, 11.25f, 1.0f);
    const Light l = slanted_light();
    struct Case {
        uint32_t px0, px1, py0, py1;   // the engine's fill rectangle, in plots
        uint32_t bpp;
        size_t   pad;
    };
    const Case cases[] = {{5, 30, 20, 24, 4, 0},    // wide and short
                          {20, 24, 3, 36, 3, 8},    // tall and narrow
                          {0, 6, 0, 5, 4, 12},      // the top-left corner
                          {41, 47, 34, 39, 3, 0},   // the bottom-right corner (to the grid's far edge)
                          {10, 40, 17, 18, 4, 4}};  // one plot row
    for (const Case& c : cases) {
        Fixture fx;
        std::vector<uint8_t> h = field_patchy(a, b, 31);
        Dest first(sw, sh, 4);
        TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, first.view()) == FillStatus::Rendered);
        // Change heights inside the rectangle and well outside it.
        const uint32_t cx = (c.px0 + c.px1) / 2, cy = (c.py0 + c.py1) / 2;
        h[cy * a + cx] = static_cast<uint8_t>(h[cy * a + cx] + 90u);
        h[c.py0 * a + c.px0] = static_cast<uint8_t>(h[c.py0 * a + c.px0] ^ 0x5Au);
        const uint32_t ox = c.px1 < 24 ? 44 : 2, oy = c.py1 < 20 ? 36 : 2;   // a height whose neighbourhood is outside the rectangle
        h[oy * a + ox] = static_cast<uint8_t>(h[oy * a + ox] + 77u);

        const Rect r = texel_rect(c.px0, c.px1, c.py0, c.py1, a, b, sw, sh);
        TK_CHECK(r.x0 < r.x1 && r.y0 < r.y1 && r.x1 <= sw && r.y1 <= sh);
        const std::vector<uint8_t> want = render_rgb(g, l, h, sw, sh);   // the oracle's whole image of the new heights

        // The witness: a second, empty cache gives a full render of the same inputs.
        Fixture full;
        Dest fd(sw, sh, 3);
        TK_CHECK(cache_fill(&full.cache, g, l, h.data(), sw, sh, fd.view()) == FillStatus::Rendered);
        TK_CHECK(fd.holds(want));

        // The rectangle is not symmetric under a flip: the check below can tell the orientation.
        unsigned vflip_differs = 0, hflip_differs = 0;
        for (uint32_t y = r.y0; y < r.y1; ++y) {
            for (uint32_t x = r.x0; x < r.x1; ++x) {
                const uint8_t* t = &want[(static_cast<size_t>(y) * sw + x) * 3];
                vflip_differs += memcmp(t, &want[(static_cast<size_t>(sh - 1 - y) * sw + x) * 3], 3) != 0;
                hflip_differs += memcmp(t, &want[(static_cast<size_t>(y) * sw + (sw - 1 - x)) * 3], 3) != 0;
            }
        }
        TK_CHECK(vflip_differs > 0 && hflip_differs > 0);

        Dest d(sw, sh, c.bpp, c.pad);
        const CacheStats before = fx.cache.stats;
        TK_CHECK(cache_fill_rect(&fx.cache, g, l, h.data(), sw, sh, d.view(), r) == FillStatus::Partial);
        TK_CHECK_EQ(fx.cache.stats.partials, before.partials + 1);
        TK_CHECK_EQ(fx.cache.stats.renders, before.renders);
        TK_CHECK(fx.cache.stats.texels > before.texels);   // something was recomputed
        for (uint32_t y = 0; y < sh; ++y) {
            for (uint32_t x = 0; x < sw; ++x) {
                const uint8_t* t = &d.buf[y * d.stride + static_cast<size_t>(x) * c.bpp];
                if (x >= r.x0 && x < r.x1 && y >= r.y0 && y < r.y1) {
                    TK_CHECK(memcmp(t, &want[(static_cast<size_t>(y) * sw + x) * 3], 3) == 0);
                    TK_CHECK(memcmp(t, &fd.buf[y * fd.stride + static_cast<size_t>(x) * 3], 3) == 0);   // and the full render's
                    if (c.bpp == 4) {
                        TK_CHECK(t[3] == 0xCD);   // byte 3 is never written
                    }
                } else {
                    for (uint32_t k = 0; k < c.bpp; ++k) {
                        TK_CHECK(t[k] == 0xCD);
                    }
                }
            }
            for (size_t p = static_cast<size_t>(sw) * c.bpp; p < d.stride; ++p) {
                TK_CHECK(d.buf[y * d.stride + p] == 0xCD);   // the row padding
            }
        }
        // The cache took the whole new image, so a whole fill now is a copy and equals the full render.
        Dest whole(sw, sh, 4);
        TK_CHECK(cache_fill(&fx.cache, g, l, h.data(), sw, sh, whole.view()) == FillStatus::Copied);
        TK_CHECK(whole.holds(want));
    }
}

}  // namespace

void run_lightmap_cache_tests() {
    TK_RUN(test_a_partial_render_of_a_sub_rectangle_writes_only_it_and_matches_the_same_region_of_a_full_render);
    TK_RUN(test_a_partial_copy_into_a_three_byte_destination_writes_exactly_the_rectangle);
    TK_RUN(test_a_fill_rectangle_outside_the_image_or_backwards_is_refused_and_writes_nothing);
    TK_RUN(test_identical_inputs_copy_the_cached_image_without_a_render);
    TK_RUN(test_a_changed_light_forces_a_full_render);
    TK_RUN(test_a_changed_geometry_size_or_scale_forces_a_full_render);
    TK_RUN(test_a_partial_change_equals_a_full_render);
    TK_RUN(test_a_single_height_renders_only_its_neighbourhood);
    TK_RUN(test_a_change_no_texel_reads_is_a_copy_and_is_remembered);
    TK_RUN(test_the_cache_is_one_block_bounded_by_the_grid_and_freed_on_shutdown);
    TK_RUN(test_a_size_change_returns_the_old_block_before_taking_the_new);
    TK_RUN(test_the_memory_figure_of_the_largest_grid_is_the_planned_size);
    TK_RUN(test_cache_bytes_refuses_what_the_lightmap_does_not_accept);
    TK_RUN(test_an_allocation_that_fails_is_a_clean_refusal_with_nothing_written);
    TK_RUN(test_a_block_the_workspace_cannot_be_bound_in_is_refused_and_returned);
    TK_RUN(test_refusals_write_nothing_and_keep_the_cache);
    TK_RUN(test_a_destination_shorter_than_its_image_is_refused_and_an_exact_one_is_filled);
    TK_RUN(test_the_refusal_is_cleared_by_the_next_fill_and_an_allocator_without_release_is_refused);
}

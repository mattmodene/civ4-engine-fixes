// tests/minimap/test_core_grids.cpp
//
// Purpose: the whole-core generator tests FIX-001 Verification (Off-game) names, end to end through the size
//          policy, the lightmap maths and the cache, on synthetic grids: 128x400, 232x224 and 400x128 (the
//          tall, the mid and the wide case) and one that fits the stock cap (132x88). Each checks that the
//          image has the planned size and the grid's true aspect, that the first row is the northern edge and
//          the first column the western edge (FIX-001 Decision item 1), that the texture outside the image is
//          left alone, and that a second fill is a copy and a changed height a partial render that equals a
//          full one. The stock cap's boundary takes the pass-through decision the policy defines; and the core
//          works at every scale the policy can return, down to a one-texel-high image and up to its widest.
//          Synthetic fields only: the terrain has the engine's vertex counts, 16 * (grid + 1) + 1 a side
//          (FIX-001, Verification, item 1: 2129 by 1425 at 132x88; 4113 by 3281 at 256x204).
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <vector>

#include "modules/minimap/core/lightmap_cache.h"
#include "modules/minimap/core/size_policy.h"
#include "tests/minimap/lightmap_oracle.h"
#include "tests/minimap/suite.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef;
using namespace civ4cef::minimap;
using namespace lmtest;

namespace {

// The engine's vertex count along a grid dimension (observed at three sizes in the diagnostic run).
uint32_t vertices_for(uint32_t grid) {
    return 16u * (grid + 1u) + 1u;
}

// The device of the stock path: 2048 a side, powers of two only.
struct FakeDevice {
    DeviceCaps caps;
};
bool read_caps(void* ctx, DeviceCaps* out) {
    *out = static_cast<FakeDevice*>(ctx)->caps;
    return true;
}

// Plain malloc as the cache's allocator.
void* test_alloc(void*, size_t bytes) {
    return malloc(bytes);
}
void test_release(void*, void* block, size_t) {
    free(block);
}
Allocator malloc_allocator() {
    return Allocator{&test_alloc, &test_release, nullptr};
}

// A terrain with one plateau, a quarter of the grid each way, in the north-west corner: flat everywhere but the
// plateau's east and south rims, which are the only slopes. The image of it therefore shows a lit L-shaped rim
// whose extent is a quarter of the image each way, in the top-left corner, if and only if the first image row
// is the northern edge, the first column the western edge, and the image covers the whole grid at its true
// aspect.
std::vector<uint8_t> plateau_field(uint32_t a, uint32_t b) {
    std::vector<uint8_t> h(static_cast<size_t>(a) * b, 0);
    for (uint32_t j = 0; j < b / 4; ++j) {
        for (uint32_t i = 0; i < a / 4; ++i) {
            h[static_cast<size_t>(j) * a + i] = 200;
        }
    }
    return h;
}

struct Result {
    SizePlan plan;
    uint32_t a, b;
};

// The bounding box of the texels of the image that are not the flat colour.
struct Box {
    uint32_t x0 = 0xFFFFFFFFu, y0 = 0xFFFFFFFFu, x1 = 0, y1 = 0;
    uint64_t count = 0;
};

Box lit_box(const std::vector<uint8_t>& tex, uint32_t tex_w, uint32_t sw, uint32_t sh, const uint8_t* flat_rgb) {
    Box box;
    for (uint32_t y = 0; y < sh; ++y) {
        for (uint32_t x = 0; x < sw; ++x) {
            const uint8_t* t = &tex[(static_cast<size_t>(y) * tex_w + x) * 4];
            if (memcmp(t, flat_rgb, 3) != 0) {
                ++box.count;
                box.x0 = x < box.x0 ? x : box.x0;
                box.y0 = y < box.y0 ? y : box.y0;
                box.x1 = x > box.x1 ? x : box.x1;
                box.y1 = y > box.y1 ? y : box.y1;
            }
        }
    }
    return box;
}

// One grid through the whole core at the engine's scale 10 on the stock device. Returns nothing; checks all of it.
void check_grid(uint32_t gw, uint32_t gh, bool expect_takeover) {
    FakeDevice dev = {{2048, 2048, 0}};
    const DeviceView view = {&read_caps, &dev};
    SizePlan plan = {};
    TK_CHECK(plan_texture(gw, gh, 10, view, &plan));
    // The decision the policy defines: the stock path for a grid that fits, a takeover for one that does not.
    TK_CHECK(fits_stock(gw, gh, 10) == !expect_takeover);

    // The planned size and the true aspect: the image is the grid times a whole scale on both axes, so its aspect
    // is the grid's exactly, and the texture is the image rounded up to powers of two in its corner.
    TK_CHECK_EQ(plan.block, 1u);
    TK_CHECK_EQ(plan.image_w, gw * plan.scale);
    TK_CHECK_EQ(plan.image_h, gh * plan.scale);
    TK_CHECK(static_cast<uint64_t>(plan.image_w) * gh == static_cast<uint64_t>(plan.image_h) * gw);
    TK_CHECK(plan.tex_w >= plan.image_w && plan.tex_h >= plan.image_h);
    TK_CHECK(plan.tex_w <= 2048 && plan.tex_h <= 2048);
    if (gh > gw) {
        TK_CHECK(plan.image_h > plan.image_w);   // a tall grid is a tall image
    } else if (gw > gh) {
        TK_CHECK(plan.image_w > plan.image_h);   // a wide one is wide
    }

    const uint32_t a = vertices_for(gw), b = vertices_for(gh);
    const Geometry g = make_geom(a, b, 11.25f, 11.25f, 1.0f);
    const Light l = make_light();
    std::vector<uint8_t> h = plateau_field(a, b);

    // The texture the engine holds: 4 bytes a texel, the whole texture 0xFF (what create leaves), the image in
    // its top-left corner.
    std::vector<uint8_t> tex(static_cast<size_t>(plan.tex_w) * plan.tex_h * 4, 0xFF);
    const ImageView dest = {tex.data(), static_cast<size_t>(plan.tex_w) * 4, 4, tex.size()};
    LightmapCache cache;
    cache_init(&cache, malloc_allocator());
    TK_CHECK(cache_fill(&cache, g, l, h.data(), plan.image_w, plan.image_h, dest) == FillStatus::Rendered);

    // The texture outside the image is untouched, and so is every fourth byte.
    for (uint32_t y = 0; y < plan.tex_h; ++y) {
        for (uint32_t x = 0; x < plan.tex_w; ++x) {
            const uint8_t* t = &tex[(static_cast<size_t>(y) * plan.tex_w + x) * 4];
            const bool inside = x < plan.image_w && y < plan.image_h;
            TK_CHECK(t[3] == 0xFF);
            if (!inside) {
                TK_CHECK(t[0] == 0xFF && t[1] == 0xFF && t[2] == 0xFF);
            }
        }
    }

    // Orientation and aspect, from the plateau's rim. The flat colour is the sun straight down on a flat surface.
    uint8_t flat[3];
    for (unsigned k = 0; k < 3; ++k) {
        flat[k] = light_channel(1.0f, l.diffuse[k], l.ambient[k]);
    }
    const Box box = lit_box(tex, plan.tex_w, plan.image_w, plan.image_h, flat);
    TK_CHECK(box.count > 0);
    // It starts at the top-left corner of the image (the north-west) ...
    TK_CHECK(box.x0 <= 1 && box.y0 <= 1);
    // ... and ends a quarter of the way across and down, at the true aspect: a swapped axis, a flipped row order
    // or a stretched image would put the end somewhere else.
    const uint32_t qx = plan.image_w / 4, qy = plan.image_h / 4;
    const uint32_t slack = plan.scale + 3;
    TK_CHECK(box.x1 + slack >= qx && box.x1 <= qx + slack);
    TK_CHECK(box.y1 + slack >= qy && box.y1 <= qy + slack);
    // Nothing is lit in the south-east half.
    for (uint32_t y = plan.image_h / 2; y < plan.image_h; ++y) {
        for (uint32_t x = 0; x < plan.image_w; ++x) {
            TK_CHECK(memcmp(&tex[(static_cast<size_t>(y) * plan.tex_w + x) * 4], flat, 3) == 0);
        }
    }
    for (uint32_t y = 0; y < plan.image_h; ++y) {
        for (uint32_t x = plan.image_w / 2; x < plan.image_w; ++x) {
            TK_CHECK(memcmp(&tex[(static_cast<size_t>(y) * plan.tex_w + x) * 4], flat, 3) == 0);
        }
    }

    // A second fill of the same inputs, into a fresh texture, is a copy and the same bytes.
    std::vector<uint8_t> tex2(tex.size(), 0xFF);
    const ImageView dest2 = {tex2.data(), dest.stride, 4, tex2.size()};
    TK_CHECK(cache_fill(&cache, g, l, h.data(), plan.image_w, plan.image_h, dest2) == FillStatus::Copied);
    TK_CHECK(tex2 == tex);
    TK_CHECK_EQ(cache.stats.renders, 1u);

    // Changed heights in the south-east (a 6 by 6 block, wide enough that a coarse image, which reads only two of
    // every three or four vertex columns, cannot miss it) are a partial render and equal a full one: the rim
    // does not move, the new block shows up at the south-east of the image.
    for (uint32_t y = b - 16; y < b - 10; ++y) {
        for (uint32_t x = a - 16; x < a - 10; ++x) {
            h[static_cast<size_t>(y) * a + x] = 255;
        }
    }
    std::vector<uint8_t> tex3(tex.size(), 0xFF);
    const ImageView dest3 = {tex3.data(), dest.stride, 4, tex3.size()};
    TK_CHECK(cache_fill(&cache, g, l, h.data(), plan.image_w, plan.image_h, dest3) == FillStatus::Partial);
    LightmapCache fresh;
    cache_init(&fresh, malloc_allocator());
    std::vector<uint8_t> tex4(tex.size(), 0xFF);
    const ImageView dest4 = {tex4.data(), dest.stride, 4, tex4.size()};
    TK_CHECK(cache_fill(&fresh, g, l, h.data(), plan.image_w, plan.image_h, dest4) == FillStatus::Rendered);
    TK_CHECK(tex3 == tex4);
    TK_CHECK(tex3 != tex);   // and the spike did show
    const Box spike = lit_box(tex3, plan.tex_w, plan.image_w, plan.image_h, flat);
    TK_CHECK(spike.x1 > plan.image_w * 3 / 4 && spike.y1 > plan.image_h * 3 / 4);   // in the south-east
    cache_shutdown(&fresh);
    cache_shutdown(&cache);
}

void test_the_tall_grid_128x400() {
    check_grid(128, 400, true);
}

void test_the_mid_grid_232x224() {
    check_grid(232, 224, true);
}

void test_the_wide_grid_400x128() {
    check_grid(400, 128, true);
}

void test_a_grid_that_fits_the_stock_cap_132x88() {
    check_grid(132, 88, false);
}

// The planned sizes of the named grids, as the policy's own worked examples have them: 232x224 gets 8 texels a
// plot and 128x400 gets 5, at the engine's scale of 10.
void test_the_planned_scales_of_the_named_grids() {
    FakeDevice dev = {{2048, 2048, 0}};
    const DeviceView view = {&read_caps, &dev};
    SizePlan p = {};
    TK_CHECK(plan_texture(232, 224, 10, view, &p));
    TK_CHECK_EQ(p.scale, 8u);
    TK_CHECK(plan_texture(128, 400, 10, view, &p));
    TK_CHECK_EQ(p.scale, 5u);
    TK_CHECK(plan_texture(400, 128, 10, view, &p));
    TK_CHECK_EQ(p.scale, 5u);
    TK_CHECK_EQ(p.image_w, 2000u);
    TK_CHECK_EQ(p.image_h, 640u);
    TK_CHECK_EQ(p.tex_w, 2048u);
    TK_CHECK_EQ(p.tex_h, 1024u);
}

// The stock cap's boundary: at the engine's scale of 10 a grid of 204 a side is 2040 texels, under the 2048 of the
// stock texture, so the stock path runs unchanged (the pass-through decision); 205 is 2050 and the module takes
// over. The decision is the policy's; the core is not involved for a grid that passes through.
void test_the_stock_cap_boundary_takes_the_pass_through_decision() {
    TK_CHECK(fits_stock(204, 204, 10));
    TK_CHECK(!fits_stock(205, 204, 10));
    TK_CHECK(!fits_stock(204, 205, 10));
    TK_CHECK(fits_stock(2048, 2048, 1));     // the cap itself
    TK_CHECK(!fits_stock(2049, 1, 1));
    TK_CHECK(fits_stock(1, 204, 10));
    // Just over the boundary the plan is the largest whole scale that fits (9 texels a plot at 205 a side).
    FakeDevice dev = {{2048, 2048, 0}};
    const DeviceView view = {&read_caps, &dev};
    SizePlan p = {};
    TK_CHECK(plan_texture(205, 204, 10, view, &p));
    TK_CHECK_EQ(p.scale, 9u);
    TK_CHECK_EQ(p.image_w, 1845u);
    TK_CHECK(plan_texture(204, 204, 10, view, &p));
    TK_CHECK_EQ(p.scale, 10u);   // untouched: the stock scale
    // The core renders the boundary grid at the stock size without trouble (it is what the stock path draws; here
    // it is only proven that the core handles it): 2040 by 2040 texels, 3281 vertices a side.
    const uint32_t a = vertices_for(204);
    const Geometry g = make_geom(a, a, 11.25f, 11.25f, 1.0f);
    const std::vector<uint8_t> h = plateau_field(a, a);
    std::vector<uint8_t> img(static_cast<size_t>(2040) * 2040 * 3);
    LightmapCache cache;
    cache_init(&cache, malloc_allocator());
    const ImageView v = {img.data(), 2040u * 3u, 3, img.size()};
    TK_CHECK(cache_fill(&cache, g, make_light(), h.data(), 2040, 2040, v) == FillStatus::Rendered);
    cache_shutdown(&cache);
}

// The core works at every scale the policy can return: across devices (the stock one, a bigger one that takes
// any size, a small one that forces block sampling, one of the widest textures) and engine scales, every plan is
// one the core accepts (its image within the texel limit, a block of memory it plans), and every image of a
// size that is cheap to draw is drawn, with the right dimensions and the planned corner of the texture.
void test_the_core_works_at_every_scale_the_policy_returns() {
    const DeviceCaps devices[] = {{2048, 2048, 0}, {4096, 4096, 1}, {8192, 8192, 0}, {256, 256, 0}, {1024, 512, 1},
                                  {16384, 16384, 1}};
    const uint32_t grids[][2] = {{128, 400}, {232, 224}, {400, 128}, {132, 88}, {59, 43}, {2, 2}, {1, 1}, {511, 7}, {7, 511}};
    const uint32_t scales[] = {1, 2, 3, 5, 8, 10, 16};
    unsigned plans = 0, rendered = 0;
    for (const DeviceCaps& caps : devices) {
        FakeDevice dev = {caps};
        const DeviceView view = {&read_caps, &dev};
        for (const auto& gr : grids) {
            for (uint32_t es : scales) {
                SizePlan p = {};
                TK_CHECK(plan_texture(gr[0], gr[1], es, view, &p));
                ++plans;
                const uint32_t a = vertices_for(gr[0]) > 8192 ? 8192 : vertices_for(gr[0]);
                const uint32_t b = vertices_for(gr[1]) > 8192 ? 8192 : vertices_for(gr[1]);
                // Every plan is within what the core accepts, and the core plans memory for it.
                TK_CHECK(static_cast<uint64_t>(p.image_w) * p.image_h <= kMaxImageTexels);
                TK_CHECK(cache_bytes(a, b, p.image_w, p.image_h) != 0);
                // Draw the ones that are cheap to draw.
                if (static_cast<uint64_t>(p.image_w) * p.image_h > 60000u || static_cast<uint64_t>(a) * b > 4000000u) {
                    continue;
                }
                const Geometry g = make_geom(a, b, 11.25f, 11.25f, 1.0f);
                const std::vector<uint8_t> h = field_patchy(a, b, 5 + gr[0]);
                std::vector<uint8_t> tex(static_cast<size_t>(p.tex_w) * p.tex_h * 4, 0xFF);
                const ImageView v = {tex.data(), static_cast<size_t>(p.tex_w) * 4, 4, tex.size()};
                LightmapCache c;
                cache_init(&c, malloc_allocator());
                TK_CHECK(cache_fill(&c, g, slanted_light(), h.data(), p.image_w, p.image_h, v) == FillStatus::Rendered);
                // The first texel row and column of the texture are the image's; the texel after the image is not.
                TK_CHECK(tex[3] == 0xFF);
                if (p.tex_w > p.image_w) {
                    TK_CHECK(tex[static_cast<size_t>(p.image_w) * 4] == 0xFF);
                }
                const std::vector<uint8_t> want = render_rgb(g, slanted_light(), h, p.image_w, p.image_h);
                for (uint32_t y = 0; y < p.image_h; ++y) {
                    for (uint32_t x = 0; x < p.image_w; ++x) {
                        TK_CHECK(memcmp(&tex[(static_cast<size_t>(y) * p.tex_w + x) * 4],
                                        &want[(static_cast<size_t>(y) * p.image_w + x) * 3], 3) == 0);
                    }
                }
                cache_shutdown(&c);
                ++rendered;
            }
        }
    }
    TK_CHECK(plans == 6u * 9u * 7u);
    TK_CHECK(rendered > 20u);   // the sweep drew a good share, not none
}

// The extremes the policy can return: the widest image (a grid 65535 across on a device that takes 65536) and the
// tallest, one texel high or wide; the ceiling's own 4096 by 4096; block sampling on the largest grid.
void test_the_extreme_plans_are_accepted_and_the_widest_and_tallest_are_drawn() {
    FakeDevice dev = {{65536, 65536, 0}};
    const DeviceView view = {&read_caps, &dev};
    SizePlan wide = {}, tall = {};
    TK_CHECK(plan_texture(65535, 1, 1, view, &wide));
    TK_CHECK(plan_texture(1, 65535, 1, view, &tall));
    TK_CHECK_EQ(wide.image_w, 65535u);
    TK_CHECK_EQ(wide.image_h, 1u);
    TK_CHECK_EQ(tall.image_w, 1u);
    TK_CHECK_EQ(tall.image_h, 65535u);
    const Light l = slanted_light();
    {
        const Geometry g = make_geom(3000, 2, 11.25f, 11.25f, 1.0f);
        const std::vector<uint8_t> h = field_patchy(3000, 2, 3);
        std::vector<uint8_t> tex(static_cast<size_t>(wide.tex_w) * wide.tex_h * 4, 0xFF);
        const ImageView v = {tex.data(), static_cast<size_t>(wide.tex_w) * 4, 4, tex.size()};
        LightmapCache c;
        cache_init(&c, malloc_allocator());
        TK_CHECK(cache_fill(&c, g, l, h.data(), wide.image_w, wide.image_h, v) == FillStatus::Rendered);
        const std::vector<uint8_t> want = render_rgb(g, l, h, wide.image_w, wide.image_h);
        for (uint32_t x = 0; x < wide.image_w; ++x) {
            TK_CHECK(memcmp(&tex[static_cast<size_t>(x) * 4], &want[static_cast<size_t>(x) * 3], 3) == 0);
        }
        cache_shutdown(&c);
    }
    {
        const Geometry g = make_geom(2, 3000, 11.25f, 11.25f, 1.0f);
        const std::vector<uint8_t> h = field_patchy(2, 3000, 4);
        std::vector<uint8_t> tex(static_cast<size_t>(tall.tex_w) * tall.tex_h * 4, 0xFF);
        const ImageView v = {tex.data(), static_cast<size_t>(tall.tex_w) * 4, 4, tex.size()};
        LightmapCache c;
        cache_init(&c, malloc_allocator());
        TK_CHECK(cache_fill(&c, g, l, h.data(), tall.image_w, tall.image_h, v) == FillStatus::Rendered);
        const std::vector<uint8_t> want = render_rgb(g, l, h, tall.image_w, tall.image_h);
        for (uint32_t y = 0; y < tall.image_h; ++y) {
            TK_CHECK(memcmp(&tex[static_cast<size_t>(y) * tall.tex_w * 4], &want[static_cast<size_t>(y) * 3], 3) == 0);
        }
        cache_shutdown(&c);
    }
    // The largest plans: a texture of exactly the ceiling, and block sampling of the largest grid.
    SizePlan big = {}, huge = {};
    FakeDevice any = {{0xFFFFFFFFu, 0xFFFFFFFFu, 1}};
    const DeviceView any_view = {&read_caps, &any};
    TK_CHECK(plan_texture(4096, 4096, 1, any_view, &big));
    TK_CHECK(cache_bytes(8192, 8192, big.image_w, big.image_h) != 0);
    TK_CHECK(plan_texture(65535, 65535, 65535, any_view, &huge));
    TK_CHECK(static_cast<uint64_t>(huge.image_w) * huge.image_h <= kMaxImageTexels);
    TK_CHECK(cache_bytes(8192, 8192, huge.image_w, huge.image_h) != 0);
}

}  // namespace

void run_core_grid_tests() {
    TK_RUN(test_the_planned_scales_of_the_named_grids);
    TK_RUN(test_the_tall_grid_128x400);
    TK_RUN(test_the_mid_grid_232x224);
    TK_RUN(test_the_wide_grid_400x128);
    TK_RUN(test_a_grid_that_fits_the_stock_cap_132x88);
    TK_RUN(test_the_stock_cap_boundary_takes_the_pass_through_decision);
    TK_RUN(test_the_core_works_at_every_scale_the_policy_returns);
    TK_RUN(test_the_extreme_plans_are_accepted_and_the_widest_and_tallest_are_drawn);
}

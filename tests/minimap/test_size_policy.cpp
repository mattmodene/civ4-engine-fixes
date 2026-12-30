// tests/minimap/test_size_policy.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the texture size policy of the minimap fix
//          (modules/minimap/core/size_policy.h; FIX-001 Decision item 5), against a fake Direct3D device.
//          It covers every case the item names: the scale chosen from the engine's own scale and the
//          budget, power-of-two rounding and the non-power-of-two device, the budget's rise to a device
//          maximum above 2048, the fallback when the capability cannot be read, and block sampling when one
//          texel per plot does not fit; the two worked examples (232x224 gets 8, 128x400 gets 5); and the
//          aspect and orientation checks on 128x400, 232x224 and 400x128 grids, for the size and for the
//          plot-to-texel mapping. A property sweep compares the unit with a brute-force oracle written
//          here, so the unit is not its own reference. Run by the core's suite (tests/minimap/suite.h).
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <stdio.h>

#include "modules/minimap/core/size_policy.h"
#include "tests/minimap/suite.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef::minimap;

namespace {

// A fake device: it answers the capability read as the test sets it, and counts the reads.
struct FakeDevice {
    bool       readable = true;
    DeviceCaps caps = {2048, 2048, 0};
    uint32_t   reads = 0;
};

bool fake_read(void* context, DeviceCaps* out) {
    FakeDevice* d = static_cast<FakeDevice*>(context);
    ++d->reads;
    if (!d->readable) {
        return false;
    }
    *out = d->caps;
    return true;
}

DeviceView view_of(FakeDevice& d) {
    return DeviceView{&fake_read, &d};
}

FakeDevice device(uint32_t max_w, uint32_t max_h, uint32_t non_pow2) {
    FakeDevice d;
    d.caps = DeviceCaps{max_w, max_h, non_pow2};
    return d;
}

FakeDevice unreadable() {
    FakeDevice d;
    d.readable = false;
    return d;
}

SizePlan plan_of(uint32_t gw, uint32_t gh, uint32_t engine_scale, FakeDevice& d) {
    SizePlan p = {};
    TK_CHECK(plan_texture(gw, gh, engine_scale, view_of(d), &p));
    return p;
}

bool is_pow2(uint32_t v) {
    return v != 0 && (v & (v - 1)) == 0;
}

// ---- the oracle: the policy written the slow way, in 64-bit arithmetic, one scale at a time

uint64_t oracle_pow2(uint64_t v) {
    uint64_t p = 1;
    while (p < v) {
        p *= 2;
    }
    return p;
}

// The owner's memory ceiling (2026-12-01), written here as a literal on purpose: 64 MiB, at 4 bytes a texel.
// The test never reads the policy's own constant for it, so a changed constant fails a test.
const uint64_t kCeilingBytes = 67108864;
const uint64_t kTexelBytes = 4;

bool oracle_fits(uint64_t w, uint64_t h, bool non_pow2, uint64_t budget) {
    const uint64_t tw = non_pow2 ? w : oracle_pow2(w);
    const uint64_t th = non_pow2 ? h : oracle_pow2(h);
    return tw <= budget && th <= budget && tw * th * kTexelBytes <= kCeilingBytes;
}

// The smallest block (1 upward, one at a time) whose image fits, for a plan that needs block sampling.
uint32_t oracle_block(uint32_t gw, uint32_t gh, bool readable, uint32_t limit, bool non_pow2, uint32_t scale_found) {
    if (scale_found != 0) {
        return 1;
    }
    const uint64_t lim = readable ? limit : 2048;
    const bool     npot = readable && non_pow2;
    // The budget the plan ends on: it rises to the device maximum only when it is above 2048.
    const uint64_t budget = lim > 2048 ? lim : (lim < 2048 ? lim : 2048);
    for (uint32_t b = 1;; ++b) {
        if (oracle_fits((gw + b - 1) / b, (gh + b - 1) / b, npot, budget)) {
            return b;
        }
    }
}

// The scale the policy must choose for a device, or 0 when block sampling is needed.
uint32_t oracle_scale(uint32_t gw, uint32_t gh, uint32_t engine_scale, bool readable, uint32_t limit, bool non_pow2) {
    uint64_t lim = readable ? limit : 2048;
    const bool npot = readable && non_pow2;
    uint64_t budget = lim < 2048 ? lim : 2048;
    for (int pass = 0; pass < 2; ++pass) {
        for (uint32_t s = engine_scale; s >= 1; --s) {
            if (oracle_fits(uint64_t{gw} * s, uint64_t{gh} * s, npot, budget)) {
                return s;
            }
        }
        if (lim <= budget) {
            break;
        }
        budget = lim;  // the rise to the device maximum, only when one texel per plot did not fit
    }
    return 0;
}

}  // namespace

// ---- fits_stock: when the detours pass through (FIX-001 item 4)

static void test_fits_stock_up_to_2048_scaled() {
    TK_CHECK(fits_stock(200, 204, 10));   // 2000 by 2040: the stock limit is 204 rows
    TK_CHECK(!fits_stock(200, 208, 10));  // 2080: the stock path caps it and overruns
    TK_CHECK(!fits_stock(232, 224, 10));
    TK_CHECK(fits_stock(256, 256, 8));    // exactly 2048
    TK_CHECK(!fits_stock(257, 256, 8));
    TK_CHECK(fits_stock(1, 1, 1));
}

static void test_fits_stock_rejects_input_outside_the_bounds() {
    TK_CHECK(!fits_stock(0, 10, 10));
    TK_CHECK(!fits_stock(10, 0, 10));
    TK_CHECK(!fits_stock(10, 10, 0));
    TK_CHECK(!fits_stock(65536, 10, 1));
    TK_CHECK(!fits_stock(10, 10, 65536));
}

// ---- the two worked examples of item 5

static void test_worked_example_232x224_gets_8_texels_per_plot() {
    FakeDevice d = unreadable();  // the budget is the stock 2048 whatever the device says
    const SizePlan p = plan_of(232, 224, 10, d);
    TK_CHECK_EQ(p.scale, 8u);
    TK_CHECK_EQ(p.block, 1u);
    TK_CHECK_EQ(p.image_w, 1856u);
    TK_CHECK_EQ(p.image_h, 1792u);
    TK_CHECK_EQ(p.tex_w, 2048u);
    TK_CHECK_EQ(p.tex_h, 2048u);
    TK_CHECK_EQ(p.budget, 2048u);
}

static void test_worked_example_128x400_gets_5_texels_per_plot() {
    FakeDevice d = unreadable();
    const SizePlan p = plan_of(128, 400, 10, d);
    TK_CHECK_EQ(p.scale, 5u);
    TK_CHECK_EQ(p.block, 1u);
    TK_CHECK_EQ(p.image_w, 640u);
    TK_CHECK_EQ(p.image_h, 2000u);
    TK_CHECK_EQ(p.tex_w, 1024u);
    TK_CHECK_EQ(p.tex_h, 2048u);
}

static void test_the_mirror_grid_400x128_gets_5_texels_per_plot() {
    FakeDevice d = unreadable();
    const SizePlan p = plan_of(400, 128, 10, d);
    TK_CHECK_EQ(p.scale, 5u);
    TK_CHECK_EQ(p.image_w, 2000u);
    TK_CHECK_EQ(p.image_h, 640u);
    TK_CHECK_EQ(p.tex_w, 2048u);
    TK_CHECK_EQ(p.tex_h, 1024u);
}

// ---- the scale never exceeds the engine's own

static void test_a_small_grid_keeps_the_engines_scale() {
    FakeDevice d = unreadable();
    const SizePlan p = plan_of(100, 100, 10, d);
    TK_CHECK_EQ(p.scale, 10u);
    TK_CHECK_EQ(p.image_w, 1000u);
    TK_CHECK_EQ(p.tex_w, 1024u);
}

static void test_the_scale_is_capped_by_the_engines_scale_not_only_the_budget() {
    FakeDevice d = unreadable();
    TK_CHECK_EQ(plan_of(100, 100, 3, d).scale, 3u);
    TK_CHECK_EQ(plan_of(100, 100, 1, d).scale, 1u);
}

static void test_a_grid_that_fits_stock_gets_the_engines_scale() {
    FakeDevice d = unreadable();
    const SizePlan p = plan_of(200, 204, 10, d);  // 2000 by 2040, which the stock path draws: 2048 square
    TK_CHECK_EQ(p.scale, 10u);
    TK_CHECK_EQ(p.tex_w, 2048u);
    TK_CHECK_EQ(p.tex_h, 2048u);
}

// ---- power-of-two rounding and the non-power-of-two device

static void test_without_non_pow2_support_the_texture_is_rounded_up_with_the_image_in_the_corner() {
    FakeDevice d = device(4096, 4096, 0);
    const SizePlan p = plan_of(232, 224, 10, d);
    TK_CHECK_EQ(p.image_w, 1856u);
    TK_CHECK_EQ(p.image_h, 1792u);
    TK_CHECK(is_pow2(p.tex_w));
    TK_CHECK(is_pow2(p.tex_h));
    TK_CHECK_EQ(p.tex_w, 2048u);
    TK_CHECK_EQ(p.tex_h, 2048u);
}

static void test_with_non_pow2_support_the_texture_is_the_image() {
    FakeDevice d = device(4096, 4096, 1);
    const SizePlan p = plan_of(232, 224, 10, d);
    TK_CHECK_EQ(p.scale, 8u);  // the budget is still 2048: the scale is the same
    TK_CHECK_EQ(p.tex_w, 1856u);
    TK_CHECK_EQ(p.tex_h, 1792u);
    TK_CHECK_EQ(p.tex_w, p.image_w);
    TK_CHECK_EQ(p.tex_h, p.image_h);
}

static void test_a_device_reporting_no_non_pow2_support_gets_powers_of_two_on_a_tall_grid() {
    FakeDevice d = device(2048, 2048, 0);
    const SizePlan p = plan_of(128, 400, 10, d);
    TK_CHECK_EQ(p.tex_w, 1024u);
    TK_CHECK_EQ(p.tex_h, 2048u);
}

static void test_a_device_with_non_pow2_support_gets_the_exact_size_on_a_tall_grid() {
    FakeDevice d = device(2048, 2048, 1);
    const SizePlan p = plan_of(128, 400, 10, d);
    TK_CHECK_EQ(p.scale, 5u);
    TK_CHECK_EQ(p.tex_w, 640u);
    TK_CHECK_EQ(p.tex_h, 2000u);
}

// ---- the device maximum: it lowers the budget, and raises it only when one texel per plot does not fit

static void test_a_larger_device_maximum_does_not_raise_the_budget_when_one_texel_per_plot_fits() {
    FakeDevice d = device(8192, 8192, 0);
    const SizePlan p = plan_of(232, 224, 10, d);
    TK_CHECK_EQ(p.scale, 8u);
    TK_CHECK_EQ(p.budget, 2048u);
    TK_CHECK_EQ(p.tex_w, 2048u);
}

static void test_a_grid_beyond_2048_raises_the_budget_to_the_device_maximum() {
    FakeDevice d = device(8192, 8192, 0);
    const SizePlan p = plan_of(3000, 100, 10, d);
    TK_CHECK_EQ(p.block, 1u);
    TK_CHECK_EQ(p.scale, 2u);  // 6000 wide fits 8192; 9000 does not
    TK_CHECK_EQ(p.image_w, 6000u);
    TK_CHECK_EQ(p.image_h, 200u);
    TK_CHECK_EQ(p.tex_w, 8192u);
    TK_CHECK_EQ(p.tex_h, 256u);
    TK_CHECK_EQ(p.budget, 8192u);
}

static void test_the_smaller_of_the_two_device_maxima_rules() {
    FakeDevice d = device(8192, 4096, 0);
    const SizePlan p = plan_of(3000, 100, 10, d);
    TK_CHECK_EQ(p.scale, 1u);  // 3000 rounds to 4096, and 6000 would round to 8192, over 4096
    TK_CHECK_EQ(p.budget, 4096u);
    TK_CHECK_EQ(p.tex_w, 4096u);
    TK_CHECK_EQ(p.tex_h, 128u);
}

static void test_with_non_pow2_support_the_raised_budget_takes_the_exact_size() {
    FakeDevice d = device(4096, 4096, 1);
    const SizePlan p = plan_of(2500, 2500, 10, d);
    TK_CHECK_EQ(p.scale, 1u);
    TK_CHECK_EQ(p.tex_w, 2500u);
    TK_CHECK_EQ(p.tex_h, 2500u);
}

static void test_a_device_maximum_below_2048_lowers_the_budget() {
    FakeDevice d = device(1024, 1024, 0);
    const SizePlan p = plan_of(232, 224, 10, d);
    TK_CHECK_EQ(p.scale, 4u);  // 928 by 896 fits 1024; 5 per plot gives 1160, which rounds to 2048
    TK_CHECK_EQ(p.budget, 1024u);
    TK_CHECK_EQ(p.tex_w, 1024u);
    TK_CHECK_EQ(p.tex_h, 1024u);
}

// ---- a capability read that fails: 2048 is assumed, the budget never rises

static void test_a_failed_read_assumes_2048_and_pow2() {
    FakeDevice d = unreadable();
    const SizePlan p = plan_of(232, 224, 10, d);
    TK_CHECK_EQ(d.reads, 1u);
    TK_CHECK_EQ(p.scale, 8u);
    TK_CHECK_EQ(p.tex_w, 2048u);
    TK_CHECK_EQ(p.budget, 2048u);
}

static void test_a_failed_read_does_not_raise_the_budget_for_a_wide_grid() {
    FakeDevice d = unreadable();
    const SizePlan p = plan_of(3000, 100, 10, d);
    TK_CHECK_EQ(p.scale, 1u);
    TK_CHECK_EQ(p.block, 2u);  // 3000 over 2048: one texel per 2 by 2 plots
    TK_CHECK_EQ(p.image_w, 1500u);
    TK_CHECK_EQ(p.image_h, 50u);
    TK_CHECK_EQ(p.tex_w, 2048u);
    TK_CHECK_EQ(p.tex_h, 64u);
    TK_CHECK_EQ(p.budget, 2048u);
}

static void test_a_missing_reader_is_a_failed_read() {
    DeviceView none = {nullptr, nullptr};
    SizePlan   p = {};
    TK_CHECK(plan_texture(232, 224, 10, none, &p));
    TK_CHECK_EQ(p.scale, 8u);
    TK_CHECK_EQ(p.budget, 2048u);
}

static void test_a_report_of_zero_maxima_is_treated_as_unreadable() {
    FakeDevice d = device(0, 0, 1);  // non_pow2 is not believed when the maxima are not reported
    const SizePlan p = plan_of(232, 224, 10, d);
    TK_CHECK_EQ(p.tex_w, 2048u);
    TK_CHECK_EQ(p.budget, 2048u);
}

// ---- block sampling

static void test_block_sampling_when_one_texel_per_plot_exceeds_the_device() {
    FakeDevice d = device(4096, 4096, 0);
    const SizePlan p = plan_of(5000, 3000, 10, d);
    TK_CHECK_EQ(p.scale, 1u);
    TK_CHECK_EQ(p.block, 2u);  // ceil(5000 / 4096)
    TK_CHECK_EQ(p.image_w, 2500u);
    TK_CHECK_EQ(p.image_h, 1500u);
    TK_CHECK_EQ(p.tex_w, 4096u);
    TK_CHECK_EQ(p.tex_h, 2048u);
    TK_CHECK_EQ(p.budget, 4096u);
}

static void test_block_sampling_widens_the_block_until_the_rounded_texture_fits() {
    // A maximum that is not a power of two, on a device with no non-power-of-two support: 2500 texels would
    // round to 4096, over 3000, so the block grows from 2 to 3 (1667 texels round to 2048).
    FakeDevice d = device(3000, 3000, 0);
    const SizePlan p = plan_of(5000, 100, 10, d);
    TK_CHECK_EQ(p.block, 3u);
    TK_CHECK_EQ(p.image_w, 1667u);
    TK_CHECK_EQ(p.image_h, 34u);
    TK_CHECK_EQ(p.tex_w, 2048u);
    TK_CHECK_EQ(p.tex_h, 64u);
}

static void test_block_sampling_with_non_pow2_support_uses_the_exact_ceiling() {
    FakeDevice d = device(4096, 4096, 1);
    const SizePlan p = plan_of(4097, 10, 10, d);
    TK_CHECK_EQ(p.block, 2u);
    TK_CHECK_EQ(p.image_w, 2049u);
    TK_CHECK_EQ(p.image_h, 5u);
    TK_CHECK_EQ(p.tex_w, 2049u);
    TK_CHECK_EQ(p.tex_h, 5u);
}

static void test_the_block_texel_samples_the_plot_at_the_centre_of_its_block() {
    FakeDevice d = device(4096, 4096, 0);
    const SizePlan p = plan_of(5000, 3000, 10, d);  // block 2
    uint32_t x = 0;
    uint32_t y = 0;
    TK_CHECK(texel_plot(p, 5000, 3000, 0, 0, &x, &y));
    TK_CHECK_EQ(x, 1u);     // block of columns 0 and 1: the centre is 1
    TK_CHECK_EQ(y, 2998u);  // the northern block holds rows 2999 and 2998
    TK_CHECK(texel_plot(p, 5000, 3000, 2499, 1499, &x, &y));
    TK_CHECK_EQ(x, 4999u);
    TK_CHECK_EQ(y, 0u);
}

static void test_the_last_block_of_an_odd_grid_is_clipped_to_the_grid() {
    FakeDevice d = device(4096, 4096, 1);
    const SizePlan p = plan_of(4097, 10, 10, d);  // block 2, 2049 texels across
    uint32_t x = 0;
    uint32_t y = 0;
    TK_CHECK(texel_plot(p, 4097, 10, 2048, 4, &x, &y));
    TK_CHECK_EQ(x, 4096u);  // 2048 * 2 + 1 = 4097 is past the last column, 4096
    TK_CHECK_EQ(y, 0u);
}

// ---- aspect and orientation on the three grids FIX-001 Verification names

static bool aspect_kept(const SizePlan& p, uint32_t gw, uint32_t gh) {
    // image_w / image_h == gw / gh, compared without division
    return uint64_t{p.image_w} * gh == uint64_t{p.image_h} * gw;
}

static void check_orientation(uint32_t gw, uint32_t gh) {
    FakeDevice d = unreadable();
    const SizePlan p = plan_of(gw, gh, 10, d);
    TK_CHECK_EQ(p.block, 1u);
    TK_CHECK(aspect_kept(p, gw, gh));
    TK_CHECK(p.tex_w >= p.image_w && p.tex_h >= p.image_h);

    uint32_t x = 99;
    uint32_t y = 99;
    // The first row of the image is the northern edge, which shows the highest grid row; its first
    // column is the western edge, grid column 0.
    TK_CHECK(texel_plot(p, gw, gh, 0, 0, &x, &y));
    TK_CHECK_EQ(x, 0u);
    TK_CHECK_EQ(y, gh - 1);
    TK_CHECK(texel_plot(p, gw, gh, p.image_w - 1, 0, &x, &y));
    TK_CHECK_EQ(x, gw - 1);
    TK_CHECK_EQ(y, gh - 1);
    TK_CHECK(texel_plot(p, gw, gh, 0, p.image_h - 1, &x, &y));
    TK_CHECK_EQ(x, 0u);
    TK_CHECK_EQ(y, 0u);
    TK_CHECK(texel_plot(p, gw, gh, p.image_w - 1, p.image_h - 1, &x, &y));
    TK_CHECK_EQ(x, gw - 1);
    TK_CHECK_EQ(y, 0u);

    // Texels outside the image draw nothing.
    TK_CHECK(!texel_plot(p, gw, gh, p.image_w, 0, &x, &y));
    TK_CHECK(!texel_plot(p, gw, gh, 0, p.image_h, &x, &y));

    // Every plot is drawn by exactly scale * scale texels, and the mapping is monotone: columns never
    // decrease along a row, rows never increase down the image.
    static uint32_t hits[400 * 232];
    const uint32_t plots = gw * gh;
    for (uint32_t i = 0; i < plots; ++i) {
        hits[i] = 0;
    }
    bool monotone = true;
    for (uint32_t ty = 0; ty < p.image_h; ++ty) {
        uint32_t last_x = 0;
        uint32_t last_y = gh;
        for (uint32_t tx = 0; tx < p.image_w; ++tx) {
            uint32_t px = 0;
            uint32_t py = 0;
            if (!texel_plot(p, gw, gh, tx, ty, &px, &py) || px >= gw || py >= gh) {
                monotone = false;
                continue;
            }
            ++hits[py * gw + px];
            monotone = monotone && px >= last_x;
            last_x = px;
            if (tx == 0) {
                monotone = monotone && py <= last_y;
                last_y = py;
            }
        }
    }
    TK_CHECK(monotone);
    uint32_t wrong = 0;
    for (uint32_t i = 0; i < plots; ++i) {
        wrong += hits[i] == p.scale * p.scale ? 0u : 1u;
    }
    TK_CHECK_EQ(wrong, 0u);
}

static void test_aspect_and_orientation_on_128x400() {
    check_orientation(128, 400);
}

static void test_aspect_and_orientation_on_232x224() {
    check_orientation(232, 224);
}

static void test_aspect_and_orientation_on_400x128() {
    check_orientation(400, 128);
}

static void test_a_tall_grid_is_taller_than_wide_in_the_texture_and_a_wide_grid_the_reverse() {
    FakeDevice d = unreadable();
    const SizePlan tall = plan_of(128, 400, 10, d);
    const SizePlan wide = plan_of(400, 128, 10, d);
    TK_CHECK(tall.image_h > tall.image_w);
    TK_CHECK(wide.image_w > wide.image_h);
    TK_CHECK_EQ(tall.image_w, wide.image_h);
    TK_CHECK_EQ(tall.image_h, wide.image_w);
}

// ---- inputs outside the bounds, determinism

static void test_invalid_input_fails_and_leaves_the_plan_unchanged() {
    FakeDevice d = unreadable();
    const SizePlan sentinel = {7, 7, 7, 7, 7, 7, 7, 7};
    SizePlan       p = sentinel;
    const uint32_t cases[][3] = {{0, 10, 10}, {10, 0, 10}, {10, 10, 0}, {65536, 10, 10}, {10, 65536, 10}, {10, 10, 65536}};
    for (const auto& c : cases) {
        TK_CHECK(!plan_texture(c[0], c[1], c[2], view_of(d), &p));
        TK_CHECK(p.scale == sentinel.scale && p.image_w == sentinel.image_w && p.budget == sentinel.budget && p.bytes == sentinel.bytes);
    }
    TK_CHECK(!plan_texture(10, 10, 10, view_of(d), nullptr));
}

static void test_the_largest_accepted_input_has_a_plan() {
    FakeDevice d = unreadable();
    SizePlan   p = {};
    TK_CHECK(plan_texture(65535, 65535, 65535, view_of(d), &p));
    TK_CHECK(p.block >= 32);  // ceil(65535 / 2048)
    TK_CHECK(p.tex_w <= 2048 && p.tex_h <= 2048);
}

static void test_the_same_input_gives_the_same_plan() {
    FakeDevice d = device(4096, 4096, 0);
    const SizePlan a = plan_of(3000, 3000, 10, d);
    const SizePlan b = plan_of(3000, 3000, 10, d);
    TK_CHECK(a.scale == b.scale && a.block == b.block && a.image_w == b.image_w && a.image_h == b.image_h &&
             a.tex_w == b.tex_w && a.tex_h == b.tex_h && a.budget == b.budget && a.bytes == b.bytes);
}

static void test_texel_plot_rejects_a_missing_output_and_an_empty_plan() {
    FakeDevice d = unreadable();
    const SizePlan p = plan_of(10, 10, 10, d);
    uint32_t x = 0;
    TK_CHECK(!texel_plot(p, 10, 10, 0, 0, nullptr, &x));
    TK_CHECK(!texel_plot(p, 10, 10, 0, 0, &x, nullptr));
    const SizePlan empty = {};
    TK_CHECK(!texel_plot(empty, 10, 10, 0, 0, &x, &x));
}

// ---- the memory ceiling (owner decision, 2026-12-01): 64 MiB of texture, at 4 bytes a texel

static void test_the_stock_regime_is_unchanged_by_the_ceiling() {
    FakeDevice d = device(8192, 8192, 0);
    const SizePlan p = plan_of(232, 224, 10, d);  // 2048 by 2048 at 4 bytes is 16 MiB, a quarter of the ceiling
    TK_CHECK_EQ(p.scale, 8u);
    TK_CHECK_EQ(p.bytes, 16777216u);
}

static void test_a_texture_of_exactly_the_ceiling_is_planned() {
    // 2049 by 2049 plots rounds to 4096 by 4096 texels: 64 MiB exactly. The budget rises to the device maximum,
    // one texel per plot fits, and two per plot (8192 by 8192, 256 MiB) does not.
    FakeDevice d = device(16384, 16384, 0);
    const SizePlan p = plan_of(2049, 2049, 10, d);
    TK_CHECK_EQ(p.scale, 1u);
    TK_CHECK_EQ(p.block, 1u);
    TK_CHECK_EQ(p.tex_w, 4096u);
    TK_CHECK_EQ(p.tex_h, 4096u);
    TK_CHECK_EQ(p.bytes, 67108864u);
    TK_CHECK_EQ(p.budget, 16384u);
}

static void test_one_texel_over_the_ceiling_is_not_planned() {
    // On a device that takes any size, 4096 by 4096 is the ceiling exactly and 4097 by 4096 is 16384 bytes over.
    FakeDevice d = device(16384, 16384, 1);
    const SizePlan at = plan_of(4096, 4096, 10, d);
    TK_CHECK_EQ(at.scale, 1u);
    TK_CHECK_EQ(at.block, 1u);
    TK_CHECK_EQ(at.bytes, 67108864u);
    const SizePlan over = plan_of(4097, 4096, 10, d);
    TK_CHECK_EQ(over.scale, 1u);
    TK_CHECK_EQ(over.block, 2u);  // block 1 would be 67125248 bytes
    TK_CHECK_EQ(over.image_w, 2049u);
    TK_CHECK_EQ(over.image_h, 2048u);
    TK_CHECK(over.bytes <= 67108864u);
}

static void test_the_ceiling_can_be_met_by_a_shape_other_than_a_square() {
    // 8192 by 2048 is also 16777216 texels: exactly the ceiling, so it is planned; one row more is not.
    FakeDevice d = device(16384, 16384, 1);
    const SizePlan at = plan_of(8192, 2048, 10, d);
    TK_CHECK_EQ(at.block, 1u);
    TK_CHECK_EQ(at.tex_w, 8192u);
    TK_CHECK_EQ(at.tex_h, 2048u);
    TK_CHECK_EQ(at.bytes, 67108864u);
    const SizePlan over = plan_of(8192, 2049, 10, d);
    TK_CHECK_EQ(over.block, 2u);
    TK_CHECK(over.bytes <= 67108864u);
}

static void test_the_scale_is_the_largest_whose_texture_stays_under_the_ceiling() {
    // The review's example (finding F6): 2100 by 2100 plots on a 16384 device that takes only powers of two used to
    // plan scale 7 (a 16384 by 16384 texture, 1 GiB). The largest scale now is 1: 4096 by 4096 is the ceiling.
    FakeDevice d = device(16384, 16384, 0);
    const SizePlan p = plan_of(2100, 2100, 10, d);
    TK_CHECK_EQ(p.scale, 1u);
    TK_CHECK_EQ(p.tex_w, 4096u);
    TK_CHECK_EQ(p.tex_h, 4096u);
    TK_CHECK_EQ(p.bytes, 67108864u);
    // A narrow grid keeps a higher scale while its texture stays under the ceiling: 3000 by 100 on that device.
    FakeDevice e = device(16384, 16384, 0);
    const SizePlan q = plan_of(3000, 100, 10, e);
    TK_CHECK_EQ(q.scale, 5u);  // 15000 by 500 rounds to 16384 by 512: 32 MiB; scale 6 is 18000 wide, over the device's 16384
    TK_CHECK(q.bytes <= 67108864u);
}

static void test_a_very_large_grid_is_block_sampled_inside_the_ceiling() {
    // The largest accepted input on a device that reports a limit that is not a limit (every bit set): the
    // texture side may be 65536 before the ceiling is applied, and 65536 * 65536 * 4 does not fit 32 bits.
    FakeDevice d = device(0xFFFFFFFFu, 0xFFFFFFFFu, 0);
    SizePlan   p = {};
    TK_CHECK(plan_texture(65535, 65535, 65535, view_of(d), &p));
    TK_CHECK_EQ(p.scale, 1u);
    TK_CHECK_EQ(p.block, 16u);  // ceil(65535 / 16) = 4096, the largest side whose square fits the ceiling
    TK_CHECK_EQ(p.image_w, 4096u);
    TK_CHECK_EQ(p.tex_w, 4096u);
    TK_CHECK_EQ(p.tex_h, 4096u);
    TK_CHECK_EQ(p.bytes, 67108864u);
    FakeDevice n = device(0xFFFFFFFFu, 0xFFFFFFFFu, 1);  // any size: still the ceiling, not the grid
    SizePlan   q = {};
    TK_CHECK(plan_texture(65535, 65535, 65535, view_of(n), &q));
    TK_CHECK_EQ(q.block, 16u);
    TK_CHECK(q.bytes <= 67108864u);
    // A very wide strip is held by the per-axis limit, not the ceiling.
    FakeDevice w = device(16384, 16384, 1);
    SizePlan   r = {};
    TK_CHECK(plan_texture(65535, 1, 65535, view_of(w), &r));
    TK_CHECK_EQ(r.block, 4u);  // ceil(65535 / 16384)
    TK_CHECK_EQ(r.image_w, 16384u);
    TK_CHECK_EQ(r.image_h, 1u);
    // An unreadable device keeps the stock budget, and the ceiling is beyond it: the answer is the old one.
    FakeDevice u = unreadable();
    SizePlan   t = {};
    TK_CHECK(plan_texture(65535, 65535, 65535, view_of(u), &t));
    TK_CHECK_EQ(t.block, 32u);  // ceil(65535 / 2048)
    TK_CHECK_EQ(t.bytes, 16777216u);
}

// ---- the property sweep against the oracle

static void test_the_plan_matches_the_oracle_across_grids_scales_and_devices() {
    const uint32_t sizes[] = {1, 2, 50, 128, 200, 204, 208, 232, 256, 400, 1000, 2048, 2049, 3000, 4096, 5000};
    const uint32_t scales[] = {1, 3, 5, 10};
    struct Dev { bool readable; uint32_t w; uint32_t h; uint32_t npot; };
    const Dev devs[] = {
        {false, 0, 0, 0}, {true, 2048, 2048, 0}, {true, 2048, 2048, 1}, {true, 4096, 4096, 0}, {true, 4096, 4096, 1},
        {true, 8192, 4096, 0}, {true, 1024, 1024, 0}, {true, 3000, 3000, 0}, {true, 3000, 3000, 1}, {true, 16384, 16384, 1},
        {true, 16384, 16384, 0}, {true, 0xFFFFFFFFu, 0xFFFFFFFFu, 0}, {true, 0xFFFFFFFFu, 0xFFFFFFFFu, 1},
    };
    uint32_t cases = 0;
    uint32_t bad = 0;
    for (const uint32_t gw : sizes) {
        for (const uint32_t gh : sizes) {
            for (const uint32_t es : scales) {
                for (const Dev& dv : devs) {
                    FakeDevice d;
                    d.readable = dv.readable;
                    d.caps = DeviceCaps{dv.w, dv.h, dv.npot};
                    SizePlan p = {};
                    ++cases;
                    if (!plan_texture(gw, gh, es, view_of(d), &p)) {
                        ++bad;
                        continue;
                    }
                    const uint32_t lim = dv.w < dv.h ? dv.w : dv.h;
                    const uint32_t want = oracle_scale(gw, gh, es, dv.readable, lim, dv.npot != 0);
                    const bool     npot = dv.readable && dv.npot != 0;
                    bool           ok = p.tex_w >= p.image_w && p.tex_h >= p.image_h && p.tex_w <= p.budget &&
                              p.tex_h <= p.budget && (npot || (is_pow2(p.tex_w) && is_pow2(p.tex_h))) &&
                              (!npot || (p.tex_w == p.image_w && p.tex_h == p.image_h));
                    // the memory ceiling holds for every plan, and the bytes field says what it is
                    ok = ok && uint64_t{p.tex_w} * p.tex_h * kTexelBytes <= kCeilingBytes &&
                         p.bytes == p.tex_w * p.tex_h * 4u;
                    if (want != 0) {
                        ok = ok && p.block == 1 && p.scale == want && p.image_w == gw * want && p.image_h == gh * want &&
                             p.scale <= es;
                    } else {
                        ok = ok && p.scale == 1 && p.block >= 2 && p.image_w == (gw + p.block - 1) / p.block &&
                             p.image_h == (gh + p.block - 1) / p.block &&
                             p.block == oracle_block(gw, gh, dv.readable, lim, dv.npot != 0, want);  // the smallest fitting block
                    }
                    // every texel maps into the grid
                    uint32_t x = 0;
                    uint32_t y = 0;
                    ok = ok && texel_plot(p, gw, gh, 0, 0, &x, &y) && x < gw && y < gh &&
                         texel_plot(p, gw, gh, p.image_w - 1, p.image_h - 1, &x, &y) && x < gw && y < gh;
                    bad += ok ? 0u : 1u;
                }
            }
        }
    }
    TK_CHECK_EQ(bad, 0u);
    TK_CHECK_EQ(cases, 16u * 16u * 4u * 13u);
}

// ---- the committed vectors (tests/minimap/size_policy_vectors.txt)

// The file is the one source of the size plan for tools that cannot run this code; the policy is the
// authority, so every line must equal what plan_texture answers on the stock device (engine scale 10,
// 2048 by 2048, powers of two only). The tests run from the repository root, where `make test` runs them.
static void test_the_committed_vectors_equal_the_policy() {
    FILE* f = fopen("tests/minimap/size_policy_vectors.txt", "r");
    TK_CHECK(f != nullptr);
    if (f == nullptr) {
        return;
    }
    FakeDevice d = device(2048, 2048, 0);
    char     line[256];
    uint32_t rows = 0;
    uint32_t bad = 0;
    while (fgets(line, sizeof line, f) != nullptr) {
        unsigned v[8] = {};
        char     tail = 0;
        if (line[0] == '#' || line[0] == '\n' || line[0] == '\0') {
            continue;
        }
        const int n = sscanf(line, "%u %u %u %u %u %u %u %u %c", &v[0], &v[1], &v[2], &v[3], &v[4], &v[5], &v[6], &v[7], &tail);
        SizePlan p = {};
        ++rows;
        if (n != 8 || !plan_texture(v[0], v[1], 10, view_of(d), &p) || p.scale != v[2] || p.block != v[3] ||
            p.image_w != v[4] || p.image_h != v[5] || p.tex_w != v[6] || p.tex_h != v[7]) {
            ++bad;
        }
    }
    fclose(f);
    TK_CHECK_EQ(bad, 0u);
    TK_CHECK(rows >= 20u);  // the file is not empty or truncated
}

void run_size_policy_tests() {
    TK_RUN(test_fits_stock_up_to_2048_scaled);
    TK_RUN(test_fits_stock_rejects_input_outside_the_bounds);
    TK_RUN(test_worked_example_232x224_gets_8_texels_per_plot);
    TK_RUN(test_worked_example_128x400_gets_5_texels_per_plot);
    TK_RUN(test_the_mirror_grid_400x128_gets_5_texels_per_plot);
    TK_RUN(test_a_small_grid_keeps_the_engines_scale);
    TK_RUN(test_the_scale_is_capped_by_the_engines_scale_not_only_the_budget);
    TK_RUN(test_a_grid_that_fits_stock_gets_the_engines_scale);
    TK_RUN(test_without_non_pow2_support_the_texture_is_rounded_up_with_the_image_in_the_corner);
    TK_RUN(test_with_non_pow2_support_the_texture_is_the_image);
    TK_RUN(test_a_device_reporting_no_non_pow2_support_gets_powers_of_two_on_a_tall_grid);
    TK_RUN(test_a_device_with_non_pow2_support_gets_the_exact_size_on_a_tall_grid);
    TK_RUN(test_a_larger_device_maximum_does_not_raise_the_budget_when_one_texel_per_plot_fits);
    TK_RUN(test_a_grid_beyond_2048_raises_the_budget_to_the_device_maximum);
    TK_RUN(test_the_smaller_of_the_two_device_maxima_rules);
    TK_RUN(test_with_non_pow2_support_the_raised_budget_takes_the_exact_size);
    TK_RUN(test_a_device_maximum_below_2048_lowers_the_budget);
    TK_RUN(test_a_failed_read_assumes_2048_and_pow2);
    TK_RUN(test_a_failed_read_does_not_raise_the_budget_for_a_wide_grid);
    TK_RUN(test_a_missing_reader_is_a_failed_read);
    TK_RUN(test_a_report_of_zero_maxima_is_treated_as_unreadable);
    TK_RUN(test_block_sampling_when_one_texel_per_plot_exceeds_the_device);
    TK_RUN(test_block_sampling_widens_the_block_until_the_rounded_texture_fits);
    TK_RUN(test_block_sampling_with_non_pow2_support_uses_the_exact_ceiling);
    TK_RUN(test_the_block_texel_samples_the_plot_at_the_centre_of_its_block);
    TK_RUN(test_the_last_block_of_an_odd_grid_is_clipped_to_the_grid);
    TK_RUN(test_aspect_and_orientation_on_128x400);
    TK_RUN(test_aspect_and_orientation_on_232x224);
    TK_RUN(test_aspect_and_orientation_on_400x128);
    TK_RUN(test_a_tall_grid_is_taller_than_wide_in_the_texture_and_a_wide_grid_the_reverse);
    TK_RUN(test_invalid_input_fails_and_leaves_the_plan_unchanged);
    TK_RUN(test_the_largest_accepted_input_has_a_plan);
    TK_RUN(test_the_same_input_gives_the_same_plan);
    TK_RUN(test_texel_plot_rejects_a_missing_output_and_an_empty_plan);
    TK_RUN(test_the_stock_regime_is_unchanged_by_the_ceiling);
    TK_RUN(test_a_texture_of_exactly_the_ceiling_is_planned);
    TK_RUN(test_one_texel_over_the_ceiling_is_not_planned);
    TK_RUN(test_the_ceiling_can_be_met_by_a_shape_other_than_a_square);
    TK_RUN(test_the_scale_is_the_largest_whose_texture_stays_under_the_ceiling);
    TK_RUN(test_a_very_large_grid_is_block_sampled_inside_the_ceiling);
    TK_RUN(test_the_plan_matches_the_oracle_across_grids_scales_and_devices);
    TK_RUN(test_the_committed_vectors_equal_the_policy);
}

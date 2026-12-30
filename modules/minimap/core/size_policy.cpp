// modules/minimap/core/size_policy.cpp
//
// Purpose: the texture size policy of the minimap fix (modules/minimap/core/size_policy.h; FIX-001
//          Decision item 5). Restricted subset, no platform header, no allocation, no state.
// Authors: Matt Modene (@mattmodene)

#include "modules/minimap/core/size_policy.h"

namespace civ4cef {
namespace minimap {

namespace {

bool valid_input(uint32_t v) {
    return v >= 1u && v <= kMaxInput;
}

// The smallest power of two that is at least `v`; 0 for 0 and for a value above 2^31.
uint32_t pow2_ceil(uint32_t v) {
    if (v == 0u || v > 0x80000000u) {
        return 0u;
    }
    uint32_t p = 1u;
    while (p < v) {
        p <<= 1;
    }
    return p;
}

// The texture an image of w by h texels needs on a device that does (non_pow2) or does not create
// textures of any size; false when either side is over `budget` or the texture is over the memory ceiling.
// The product is formed in 64 bits: a side may be 2^31 and a device may report any maximum.
bool texture_for(uint32_t w, uint32_t h, bool non_pow2, uint32_t budget, uint32_t* tex_w, uint32_t* tex_h) {
    const uint32_t tw = non_pow2 ? w : pow2_ceil(w);
    const uint32_t th = non_pow2 ? h : pow2_ceil(h);
    if (tw == 0u || th == 0u || tw > budget || th > budget) {
        return false;
    }
    if (static_cast<uint64_t>(tw) * th * kBytesPerTexel > kTextureByteCeiling) {
        return false;
    }
    *tex_w = tw;
    *tex_h = th;
    return true;
}

// The largest scale from 1 to `engine_scale` whose image fits `budget` and the memory ceiling, or 0 when
// scale 1 does not. Both sides, and so the bytes, grow with the scale, so the fitting scales are a prefix of
// 1..engine_scale and a bisection finds its end.
uint32_t largest_scale(uint32_t grid_w, uint32_t grid_h, uint32_t engine_scale, bool non_pow2, uint32_t budget) {
    uint32_t unused_w = 0u;
    uint32_t unused_h = 0u;
    if (!texture_for(grid_w, grid_h, non_pow2, budget, &unused_w, &unused_h)) {
        return 0u;
    }
    uint32_t lo = 1u;             // fits
    uint32_t hi = engine_scale;   // may not
    while (lo < hi) {
        const uint32_t mid = lo + (hi - lo + 1u) / 2u;
        if (texture_for(grid_w * mid, grid_h * mid, non_pow2, budget, &unused_w, &unused_h)) {
            lo = mid;
        } else {
            hi = mid - 1u;
        }
    }
    return lo;
}

uint32_t min_u32(uint32_t a, uint32_t b) {
    return a < b ? a : b;
}

}  // namespace

bool fits_stock(uint32_t grid_w, uint32_t grid_h, uint32_t engine_scale) {
    if (!valid_input(grid_w) || !valid_input(grid_h) || !valid_input(engine_scale)) {
        return false;
    }
    return grid_w * engine_scale <= kStockTextureMax && grid_h * engine_scale <= kStockTextureMax;
}

bool plan_texture(uint32_t grid_w, uint32_t grid_h, uint32_t engine_scale, const DeviceView& device, SizePlan* out) {
    if (out == nullptr || !valid_input(grid_w) || !valid_input(grid_h) || !valid_input(engine_scale)) {
        return false;
    }

    // What the device can do. An unreadable or nonsensical report counts as not readable: the stock
    // maximum is assumed and non-power-of-two sizes are not used.
    uint32_t limit = kStockTextureMax;
    bool     non_pow2 = false;
    DeviceCaps caps = {0u, 0u, 0u};
    if (device.read != nullptr && device.read(device.context, &caps) && caps.max_texture_width != 0u &&
        caps.max_texture_height != 0u) {
        limit = min_u32(caps.max_texture_width, caps.max_texture_height);
        non_pow2 = caps.non_pow2 != 0u;
    }

    SizePlan plan = {0u, 1u, 0u, 0u, 0u, 0u, 0u, 0u};

    // Steps 1 and 2: the budget is the stock maximum (or the device's, when that is lower), and rises to the
    // device's maximum only when one texel per plot does not fit it.
    uint32_t budget = min_u32(kStockTextureMax, limit);
    uint32_t scale = largest_scale(grid_w, grid_h, engine_scale, non_pow2, budget);
    if (scale == 0u && limit > budget) {
        budget = limit;
        scale = largest_scale(grid_w, grid_h, engine_scale, non_pow2, budget);
    }
    if (scale != 0u) {
        plan.scale = scale;
        plan.block = 1u;
        plan.image_w = grid_w * scale;
        plan.image_h = grid_h * scale;
        plan.budget = budget;
        texture_for(plan.image_w, plan.image_h, non_pow2, budget, &plan.tex_w, &plan.tex_h);
        plan.bytes = plan.tex_w * plan.tex_h * kBytesPerTexel;  // within the ceiling: texture_for said so
        *out = plan;
        return true;
    }

    // Step 3: one texel per block of plots. Start from ceil(larger dimension / maximum) and widen the block
    // until the texture (rounded up to a power of two where it must be) fits the budget and the memory
    // ceiling; a 1 by 1 image always does.
    const uint32_t larger = grid_w > grid_h ? grid_w : grid_h;
    uint32_t block = (larger - 1u) / budget + 1u;  // ceil(larger / budget), without the overflow of larger + budget on a device that reports 2^32 - 1
    for (;;) {
        const uint32_t w = (grid_w + block - 1u) / block;
        const uint32_t h = (grid_h + block - 1u) / block;
        if (texture_for(w, h, non_pow2, budget, &plan.tex_w, &plan.tex_h)) {
            plan.scale = 1u;
            plan.block = block;
            plan.image_w = w;
            plan.image_h = h;
            plan.budget = budget;
            plan.bytes = plan.tex_w * plan.tex_h * kBytesPerTexel;
            *out = plan;
            return true;
        }
        ++block;
    }
}

bool texel_plot(const SizePlan& plan, uint32_t grid_w, uint32_t grid_h, uint32_t tx, uint32_t ty, uint32_t* plot_x,
                uint32_t* plot_y) {
    if (plot_x == nullptr || plot_y == nullptr || !valid_input(grid_w) || !valid_input(grid_h) ||
        plan.scale == 0u || plan.block == 0u || tx >= plan.image_w || ty >= plan.image_h) {
        return false;
    }
    uint32_t col = 0u;  // the plot's column, from grid column 0
    uint32_t row = 0u;  // the plot's row counted from the northern edge, that is from the last grid row
    if (plan.block == 1u) {
        col = tx / plan.scale;
        row = ty / plan.scale;
    } else {
        col = tx * plan.block + plan.block / 2u;
        row = ty * plan.block + plan.block / 2u;
    }
    if (col >= grid_w) {
        col = grid_w - 1u;
    }
    if (row >= grid_h) {
        row = grid_h - 1u;
    }
    *plot_x = col;
    *plot_y = grid_h - 1u - row;
    return true;
}

}  // namespace minimap
}  // namespace civ4cef

// modules/minimap/core/size_policy.h
//
// Purpose: the texture size policy of the minimap fix (FIX-001 Decision item 5), as a portable unit: it
//          chooses how many texels each plot gets, how large the Direct3D texture must be, and which plot
//          each texel draws, from the grid size, the engine's own scale and what the device can do. It
//          includes no platform header, allocates nothing, reads no clock and holds no state, so every
//          answer is a pure function of its arguments and the unit tests run it against a fake device.
//          The shell (the part that talks to the engine) reads the device capabilities and calls
//          the engine's CreateTexture routine with the answer; none of that is here.
// Authors: Matt Modene (@mattmodene)
//
// The policy, in the order it is applied (FIX-001 item 5, with the owner's memory ceiling of 2026-12-01):
//   1. The scale is the largest whole number of texels per plot, no more than the engine's own, for
//      which the texture stays within a budget of 2048 per axis (the stock maximum, so memory never
//      exceeds stock). The texture is the image's size rounded up to a power of two, or the image's own
//      size where the device reports support for non-power-of-two sizes.
//   2. If even one texel per plot does not fit the budget (a grid beyond 2048 in a dimension, far beyond
//      what the game's memory allows today), the budget rises to the device's maximum texture size, and
//      step 1 is repeated. If the maximum cannot be read, 2048 is assumed and the budget does not rise.
//      A device maximum below 2048 lowers the budget to it: a texture the device cannot create is never
//      planned.
//   3. If one texel per plot still does not fit, each texel draws the plot at the centre of a block of
//      `block` by `block` plots, `block` being the smallest whole number for which the image fits (at least
//      ceil(larger grid dimension / maximum)).
//   Every texture the policy plans, in every step, also stays within a hard memory ceiling of
//   kTextureByteCeiling bytes (kBytesPerTexel per texel, the rounded texture and not the image), so the
//   largest scale is the largest whose texture fits both the per-axis budget and the ceiling, and a
//   raised budget can never plan a texture beyond the ceiling whatever the device allows. The stock
//   regime is untouched: a texture within 2048 per axis is at most 2048 * 2048 * 4 = 16 MiB.
//   The image sits in the corner of the texture at texel (0, 0): its first row is the northern edge, which
//   shows the highest grid row, and its first column is the western edge, grid column 0 (FIX-001 item 1).
//
// Bounds: a grid dimension and the engine's scale are each from 1 to 65535, so no product overflows 32 bits.

#ifndef CIV4CEF_MINIMAP_SIZE_POLICY_H
#define CIV4CEF_MINIMAP_SIZE_POLICY_H

#include <stdint.h>

namespace civ4cef {
namespace minimap {

// The stock path's maximum texture size per axis (FIX-001 item 5).
constexpr uint32_t kStockTextureMax = 2048;

// Largest value accepted for a grid dimension and for the engine's scale.
constexpr uint32_t kMaxInput = 65535;

// The hard memory ceiling of a planned texture (owner decision, 2026-12-01; FIX-001 item 5): 64 MiB, which is
// four times the stock maximum (2048 * 2048 * 4 bytes = 16 MiB) and the size of a 4096 by 4096 texture, the
// largest power-of-two texture the raised budget can reach. The game is a 32-bit process, and the engine keeps
// the texture twice (its own pixel buffer, and the device's copy), so the ceiling is 128 MiB of a 2 GiB address
// space at most.
constexpr uint32_t kBytesPerTexel = 4;  // the engine's pixel buffer is 3 or 4 bytes per texel; 4 is the worst case
constexpr uint32_t kTextureByteCeiling = 64u * 1024u * 1024u;

// What the shell reads from the Direct3D device at d3d-ready.
struct DeviceCaps {
    uint32_t max_texture_width;   // 0 means not reported
    uint32_t max_texture_height;  // 0 means not reported
    uint32_t non_pow2;            // 1 when textures of any size may be created, 0 when only powers of two
};

// The capability reader the shell injects: fills `*out` and returns true, or returns false when the
// capabilities cannot be read (then `*out` is not used). A null function means they cannot be read.
using ReadCapsFn = bool (*)(void* context, DeviceCaps* out);

struct DeviceView {
    ReadCapsFn read;
    void*      context;
};

struct SizePlan {
    uint32_t scale;    // texels per plot along each axis, 1 or more; 1 when block sampling
    uint32_t block;    // plots per texel along each axis, 1 or more; above 1 only when block sampling
    uint32_t image_w;  // the image, in texels
    uint32_t image_h;
    uint32_t tex_w;    // the texture to create: the image in its top-left corner
    uint32_t tex_h;
    uint32_t budget;   // the per-axis limit the plan fits within
    uint32_t bytes;    // tex_w * tex_h * kBytesPerTexel: at most kTextureByteCeiling
};

// True when the stock path draws this grid correctly: both scaled dimensions, grid times the engine's
// scale, are at most 2048 (FIX-001 item 4: the detours then pass through). False for a grid or a scale
// outside 1 to kMaxInput.
bool fits_stock(uint32_t grid_w, uint32_t grid_h, uint32_t engine_scale);

// Plans the texture. Returns false, and leaves `*out` unchanged, only for a grid or a scale outside 1 to
// kMaxInput or a null `out`; every valid input has a plan (the block sampling of step 3 always fits the
// budget and the memory ceiling: a 1 by 1 image is the limit).
bool plan_texture(uint32_t grid_w, uint32_t grid_h, uint32_t engine_scale, const DeviceView& device, SizePlan* out);

// The plot the texel (tx, ty) of the image draws, in the plan's mapping: with block 1 the plot containing
// the texel, with a larger block the plot at the centre of the texel's block (clipped to the grid). Row ty
// counts down from the northern edge, so the plot's row is counted from the grid's last row. Returns false
// for a texel outside the image or a plan or grid that is not valid.
bool texel_plot(const SizePlan& plan, uint32_t grid_w, uint32_t grid_h, uint32_t tx, uint32_t ty, uint32_t* plot_x,
                uint32_t* plot_y);

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_MINIMAP_SIZE_POLICY_H

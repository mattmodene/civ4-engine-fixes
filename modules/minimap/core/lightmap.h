// modules/minimap/core/lightmap.h
//
// Purpose: the lightmap maths of the minimap fix (FIX-001 Recommended Design, part 3) as a portable unit: the
//          engine's sun lightmap of the terrain heightfield, computed from the inputs the engine already
//          holds (the height bytes, the terrain geometry and the sun's three vectors) with single-precision
//          maths of our own. It includes no platform header and no standard library, allocates nothing,
//          reads only its arguments and writes only the image and workspace it is handed, so every answer is
//          a pure function of its arguments and the native tests drive it over synthetic heightfields.
//          What reaches the engine (reading the inputs, the bounded write into its pixel buffer, the
//          revision bump) is the shell's and is not here; the cache that skips unchanged fills is
//          lightmap_cache.h.
// Authors: Matt Modene (@mattmodene)
//
// What one texel is (docs/minimap-engine-findings.md, "Colours: a sun lightmap of the heightfield"; every
// fact there is [binary: GOG exe] and confirmed on the Steam build by the A/B runs of 2026-12-01):
//   - The heights are one unsigned byte per vertex, A vertices across (stride A) and B rows. Vertex (i, j)
//     lies at (origin_x + i * cell_x, origin_y - j * cell_y): rows run SOUTH from the node origin, which is
//     the north-west corner of the world rectangle (-ex/2, +ey/2), ex = (A-1) * cell_x, ey = (B-1) * cell_y.
//     So image row 0 is the northern edge (vertex row 0) and image column 0 the western edge (vertex column 0).
//   - Each cell (i, j) is split along the diagonal from vertex (i+1, j) to (i, j+1) into the faces
//     (v00, v10, v01) and (v10, v11, v01), whose normals are
//         (-(h10-h00) * hs * cy,  (h01-h00) * hs * cx,  cx * cy)   and
//         (-(h11-h01) * hs * cy,  (h11-h10) * hs * cx,  cx * cy),   each normalised.
//   - A vertex normal is the sum of the six unit face normals that touch it (faces outside the grid count as
//     (0, 0, 1)), normalised; a length at or below 1e-6 gives the zero vector.
//   - A texel (c, r) of an image of sw by sh texels is at world (xmin + c * dx, ymax + r * dy), with
//     dx = ex / sw and dy = -ey / sh. Its cell is trunc(pos / extent * (count - 1)), 0 below 0 and the last
//     vertex past the extent; past the grid's last vertex, or on the last vertex row, the normal is (0, 0, 1);
//     otherwise the four vertex normals are blended along x on the two rows and then along y, and normalised.
//   - Each channel is trunc(255 * clamp(0.5 * (d * diffuse + ambient), 0, 1)), d = -(direction . N), written
//     to bytes 0, 1 and 2 (red, green, blue) of the texel. Byte 3, where there is one, is never written.
//
// Memory and speed: no array of normals is kept. The image is produced in columns of kChunkTexels texels,
// and for each image row only the two vertex rows the row falls between are computed, from three rows of
// face normals, in a workspace of about 100 bytes per vertex column (workspace_bytes) whatever the image
// size. The face normal of a flat cell is formed once. The result is bit for bit what a whole-grid array of
// normals gives, because every sum is taken in the same order.
//
// Rounding: single precision, the engine's operation order where it is cheap. Stock runs on x87 at 24-bit
// precision; the two differ by at most 1 per byte, and on a 10-million-byte comparison in game nine bytes
// differed, each by 1 (FIX-001, Verification, item 2). Bit-exactness with the stock fill is not claimed.

#ifndef CIV4CEF_MINIMAP_LIGHTMAP_H
#define CIV4CEF_MINIMAP_LIGHTMAP_H

#include <stddef.h>
#include <stdint.h>

#include "vendor/loader/lib/fixkit/fmath.h"
#include "modules/minimap/core/size_policy.h"

namespace civ4cef {
namespace minimap {

// Both vertex counts of a terrain are from 2 to 8192 (FIX-001 Recommended Design, part 4).
constexpr uint32_t kMinVertices = 2;
constexpr uint32_t kMaxVertices = 8192;

// The engine's terrain has kVerticesPerPlot * (grid + 1) + 1 vertices a side (FIX-001 Decision, Corrected figure: 4113 at 256 plots),
// so the lightmap's vertex bound caps the grid: the largest side whose terrain it accepts, 510 plots (a side of 511 has 8193
// vertices). A larger grid is refused at the fill, which then draws nothing (a blank minimap, not the stock one); this is the module's real handled maximum.
constexpr uint32_t kVerticesPerPlot = 16;
constexpr uint32_t kMaxGridSide = (kMaxVertices - 1) / kVerticesPerPlot - 1;

// The most texels an image has: the size policy's ceiling on a planned texture, at its bytes per texel. The
// image sits inside the texture, so no plan the size policy returns has more.
constexpr uint32_t kMaxImageTexels = kTextureByteCeiling / kBytesPerTexel;

// Texel columns rendered together. A column block keeps the working rows small (cache-resident) and the
// workspace independent of the image width.
constexpr uint32_t kChunkTexels = 256;

// The terrain geometry the engine holds (inputs, read once per fill by the shell).
struct Geometry {
    uint32_t a;             // vertices across (the stride of the height array)
    uint32_t b;             // vertex rows
    float    cell_x;        // the distance between vertex columns
    float    cell_y;        // the distance between vertex rows
    float    height_scale;  // the world height of one height byte
    float    origin_x;      // the scene node's translation: where vertex (0, 0) lies
    float    origin_y;
};

// The sun light the engine holds: the colours are taken unscaled (the light's dimmer is not used).
struct Light {
    float ambient[3];
    float diffuse[3];
    float direction[3];  // the direction the light travels, about unit length
};

// Why a set of inputs is refused. Each is a distinct, loggable reason (`refusal_word`).
enum class Refusal : uint32_t {
    None = 0,
    VertexCount,   // a or b outside 2 to 8192
    CellSize,      // a cell size not finite and above 0, or an extent or cell area that overflows
    HeightScale,   // the height scale not finite and above 0, or a height product that overflows or exceeds 1e15
    Origin,        // not finite, or not within one cell of the north-west corner (-ex/2, +ey/2)
    Light,         // a light component not finite
    SunDirection,  // the direction's length outside 0.9 to 1.1
};

// The structural checks of the inputs, in the order of the enum. Returns Refusal::None for inputs the maths
// is defined for. The origin check is what pins the corner: an origin at the south-west corner is refused.
Refusal check_inputs(const Geometry& g, const Light& l);

// The refusal as a short lower-case token for the log (`vertex-count`, `cell-size`, ...); `none` for None.
const char* refusal_word(Refusal r);

// ---- the steps (each one is a unit of the tests; the render loop calls these same definitions)

// The stock cell index of a position `pos` along an axis of length `extent` with `count` vertices: 0 below 0,
// the last vertex (count - 1) above the extent, else trunc(pos / extent * (count - 1)). A NaN gives 0.
inline uint32_t cell_index(float pos, float extent, uint32_t count) {
    if (!(pos >= 0.0f)) {
        return 0;
    }
    if (pos > extent) {
        return count - 1;
    }
    return static_cast<uint32_t>(pos / extent * static_cast<float>(count - 1));
}

// One component of the normal at a point of a cell: the four vertex values blended along x (weights omfx and
// fx) on the two vertex rows, then along y (weights omfy and fy). `omfx` is 1 - fx and `omfy` is 1 - fy, passed
// in because the render loop forms them once per column and per row. The three components are then normalised
// with normalise3 (zero below 1e-6).
inline float blend_component(float n00, float n10, float n01, float n11, float fx, float omfx, float fy,
                             float omfy) {
    const float top = n00 * omfx + n10 * fx;
    const float bot = n01 * omfx + n11 * fx;
    return top * omfy + bot * fy;
}

// One channel of one texel: trunc(255 * clamp(0.5 * (d * diffuse + ambient), 0, 1)), d = -(direction . N).
inline uint8_t light_channel(float d, float diffuse, float ambient) {
    return civml::unit_to_byte(civml::clamp01(0.5f * (d * diffuse + ambient)));
}

// ---- the image

// Where an image is written: `base` is texel (0, 0), a row is `stride` bytes, a texel is `bpp` bytes (3 or 4),
// and `bytes` is the size of the caller's memory from `base` on. Only bytes 0 to 2 of a texel are written, and
// nothing past `bytes`: an image of sw by sh texels needs (sh - 1) * stride + sw * bpp of them, and a view with
// fewer is refused (view_fits), never trusted. Every row offset is then within `bytes`.
struct ImageView {
    uint8_t* base;
    size_t   stride;
    uint32_t bpp;
    size_t   bytes;
};

// True when `v` can hold an image of sw by sh texels: a base, 3 or 4 bytes a texel, a stride of at least a row,
// and (sh - 1) * stride + sw * bpp within `bytes`, formed in 64 bits so a large stride cannot wrap.
inline bool view_fits(const ImageView& v, uint32_t sw, uint32_t sh) {
    if (v.base == nullptr || (v.bpp != 3 && v.bpp != 4) || sw == 0 || sh == 0 ||
        static_cast<uint64_t>(sw) * sh > kMaxImageTexels) {
        return false;
    }
    // sh is then below 2^24, so a stride below 2^40 cannot overflow the product below, on a 64-bit host too.
    const uint64_t row = static_cast<uint64_t>(sw) * v.bpp;
    if (static_cast<uint64_t>(v.stride) < row || static_cast<uint64_t>(v.stride) >= (static_cast<uint64_t>(1) << 40)) {
        return false;
    }
    const uint64_t need = static_cast<uint64_t>(sh - 1) * static_cast<uint64_t>(v.stride) + row;
    return need <= static_cast<uint64_t>(v.bytes);
}

// A rectangle of texels, half-open: columns x0 to x1 - 1 and rows y0 to y1 - 1. Empty when x0 >= x1 or y0 >= y1.
struct Rect {
    uint32_t x0, y0, x1, y1;
};

// Working memory of a render. `workspace_bytes(a)` bytes, 4-byte aligned, bound once per vertex-column count;
// the contents between calls mean nothing and need no clearing.
struct Workspace {
    uint32_t* col_cell;     // per column of a block: the cell index
    float*    col_frac;     //   and the fraction across the cell
    float*    col_inv;      //   and 1 minus it
    float*    blend[3];     // per column of a block: the blended normal of a row, before it is normalised
    uint8_t*  shade[3];     //   and the three channel bytes of a row, before they are interleaved
    float*    faces[3];     // three rows of face normals, (a - 1) cells of two faces each
    float*    verts[2];     // two rows of vertex normals, a vertices each
    uint32_t  a;
    uint32_t  face_tag[3];  // which cell row each face row holds
    uint32_t  vert_tag[2];  // which vertex row each vertex row holds
};

// The bytes a workspace for `a` vertex columns needs; 0 for an `a` outside 2 to 8192.
size_t workspace_bytes(uint32_t a);

// Binds `ws` over `memory` (at least workspace_bytes(a) bytes, 4-byte aligned). Returns false, leaving `*ws`
// unchanged, for a null argument, a bad `a`, too few bytes or a misaligned pointer.
bool bind_workspace(Workspace* ws, void* memory, size_t bytes, uint32_t a);

// The unit normal at vertex (i, j) of the heightfield, into `out[3]`, by the same code the render uses (the six
// faces, in the same order). For tests and diagnostics: it needs a bound workspace and returns false for an
// input check_inputs refuses (with no light), a null argument or an (i, j) outside the grid.
bool vertex_normal(const Geometry& g, const uint8_t* heights, Workspace* ws, uint32_t i, uint32_t j, float* out);

#ifdef CIV4CEF_TEST_BUILD
// TEST BUILDS ONLY (the oracle, oracle.h; absent from a release, which check-no-oracle holds): the unit normal the
// render computes for texel (c, r) of an image sw by sh texels, into `out[3]`, by the same steps as render_block (the
// stock cell and fractions of the column and row, the vertex normals of the four corners, the blend, the
// normalisation, and (0, 0, 1) on the last vertex row or column). It reads only `heights` and the geometry and takes
// no input from the engine's sampler, so it is the module's own normal for the texel. Needs a bound workspace for
// g.a; returns false for inputs check_inputs refuses (with no light), a null argument, a texel outside the image or
// an image of no texels. It is one texel at a time and slow; the oracle calls it a few thousand times.
bool texel_normal(const Geometry& g, const uint8_t* heights, uint32_t sw, uint32_t sh, Workspace* ws, uint32_t c,
                  uint32_t r, float* out);
#endif

enum class RenderResult : uint32_t {
    Ok = 0,
    BadInputs,     // check_inputs refused (the reason is check_inputs's)
    BadImage,      // sw or sh is 0, or the image has more than kMaxImageTexels texels, or the view does not hold it
    BadRect,       // the rectangle is not inside the image
    BadWorkspace,  // not bound, or bound for another a
    BadHeights,    // no height array
};

// Renders the texels of `rect` of an image sw by sh texels into `out`, from `heights` (g.a * g.b bytes, row
// major, stride g.a). The image is the whole world rectangle at sw by sh texels whatever the size policy's
// scale or block: the stock mapping. Writes only the rect's texels (bytes 0 to 2 of each) and the workspace;
// on a refusal it writes nothing. An empty rect is Ok and writes nothing.
//
// Every texel depends only on the heights within two vertices of its cell, and on the geometry and light, so
// a rect rendered alone holds exactly the bytes the same rect of a whole-image render holds (touched_rect).
RenderResult render(const Geometry& g, const Light& l, const uint8_t* heights, uint32_t sw, uint32_t sh,
                    Workspace* ws, const ImageView& out, const Rect& rect);

// The texels whose bytes can change when the heights in the vertex rectangle [hx0, hx1] x [hy0, hy1]
// (inclusive, vertex coordinates) change: the texels whose normal reads any of them. Always the same
// answer for the same arguments; empty when no texel reads them. The rectangle is conservative: a texel
// outside it is certainly unchanged. `g` must pass check_inputs and sw, sh must be at least 1.
Rect touched_rect(const Geometry& g, uint32_t sw, uint32_t sh, uint32_t hx0, uint32_t hy0, uint32_t hx1,
                  uint32_t hy1);

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_MINIMAP_LIGHTMAP_H

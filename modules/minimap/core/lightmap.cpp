// modules/minimap/core/lightmap.cpp
//
// Purpose: implementation of lightmap.h, the lightmap maths of the minimap fix (FIX-001 Recommended Design,
//          part 3). Portable, allocation-free, no platform header. Written from the design record and
//          docs/minimap-engine-findings.md; the maths was proven in game by a throwaway harness of the loader
//          (FIX-001, Verification, item 2) and is written again here in this repository's own structure.
// Authors: Matt Modene (@mattmodene)

#include "modules/minimap/core/lightmap.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace minimap {

namespace {

constexpr uint32_t kNoTag = 0xFFFFFFFFu;

// Everything a render call computes once and reads in the loops.
struct Frame {
    const Geometry* g;
    const Light*    l;
    const uint8_t*  heights;
    Workspace*      ws;
    uint32_t        sw, sh;
    float           ex, ey;        // the world rectangle's extent: (a-1) * cell_x and (b-1) * cell_y
    float           xmin, ymax;    // its north-west corner (-ex/2, +ey/2)
    float           dx, dy;        // one texel step: ex / sw east, ey / sh south (dy is negative)
    float           hcy, hcx, cxy; // the face normal's products, formed once
    uint8_t         up[3];         // the colour of the normal (0, 0, 1)
};

// The constants of a call that depend on the geometry alone.
void init_frame(Frame* f, const Geometry& g, const uint8_t* heights, uint32_t sw, uint32_t sh, Workspace* ws) {
    f->g = &g;
    f->heights = heights;
    f->ws = ws;
    f->sw = sw;
    f->sh = sh;
    f->ex = static_cast<float>(g.a - 1) * g.cell_x;
    f->ey = static_cast<float>(g.b - 1) * g.cell_y;
    f->xmin = f->ex * -0.5f;
    f->ymax = f->ey * 0.5f;
    f->dx = f->ex / static_cast<float>(sw);
    f->dy = -f->ey / static_cast<float>(sh);
    f->hcy = g.height_scale * g.cell_y;
    f->hcx = g.height_scale * g.cell_x;
    f->cxy = g.cell_x * g.cell_y;
}

// The three bytes of a texel whose normal is `n`.
inline void shade(const Light& l, const float* n, uint8_t* rgb) {
    const float d = -(l.direction[0] * n[0] + l.direction[1] * n[1] + l.direction[2] * n[2]);
    rgb[0] = light_channel(d, l.diffuse[0], l.ambient[0]);
    rgb[1] = light_channel(d, l.diffuse[1], l.ambient[1]);
    rgb[2] = light_channel(d, l.diffuse[2], l.ambient[2]);
}

// Stores (x, y, z) scaled to unit length, or the zero vector below 1e-6 (what normalise3 does), at index `i` of
// three arrays. No branch: both outcomes are formed and one selected, so a loop of these can be vectorised;
// every operation is the one normalise3 makes, in the same order, so the bits are the same.
inline void store_unit(float x, float y, float z, float* __restrict ox, float* __restrict oy, float* __restrict oz,
                       size_t i) {
    const float len = sqrt_f(x * x + y * y + z * z);
    const float inv = 1.0f / len;
    const bool  ok = len > 1e-6f;
    ox[i] = ok ? x * inv : 0.0f;
    oy[i] = ok ? y * inv : 0.0f;
    oz[i] = ok ? z * inv : 0.0f;
}

// The face normals of the cells (flo to fhi) of cell row `cj`, in a slot of the workspace: six arrays of a - 1
// floats (face 1's x, y and z, then face 2's), reused while the row is wanted again.
const float* face_row(Frame& f, uint32_t cj, uint32_t flo, uint32_t fhi) {
    Workspace& ws = *f.ws;
    const uint32_t slot = cj % 3u;
    float* out = ws.faces[slot];
    if (ws.face_tag[slot] == cj) {
        return out;
    }
    ws.face_tag[slot] = cj;
    const size_t cells = f.g->a - 1;
    float* __restrict f1x = out;
    float* __restrict f1y = out + cells;
    float* __restrict f1z = out + 2 * cells;
    float* __restrict f2x = out + 3 * cells;
    float* __restrict f2y = out + 4 * cells;
    float* __restrict f2z = out + 5 * cells;
    const uint8_t* __restrict r0 = f.heights + static_cast<size_t>(cj) * f.g->a;
    const uint8_t* __restrict r1 = r0 + f.g->a;
    const float hcy = f.hcy, hcx = f.hcx, cxy = f.cxy;
    for (uint32_t i = flo; i <= fhi; ++i) {
        const int h00 = r0[i], h10 = r0[i + 1], h01 = r1[i], h11 = r1[i + 1];
        // Face 1 (v00, v10, v01) and face 2 (v10, v11, v01): the split runs from (i+1, j) to (i, j+1).
        store_unit(-static_cast<float>(h10 - h00) * hcy, static_cast<float>(h01 - h00) * hcx, cxy, f1x, f1y, f1z, i);
        store_unit(-static_cast<float>(h11 - h01) * hcy, static_cast<float>(h11 - h10) * hcx, cxy, f2x, f2y, f2z, i);
    }
    return out;
}

// The vertex normals of vertex row `vj`, columns vlo to vhi, into a slot of the workspace (three arrays of a
// floats: x, y, z). The six faces that touch a vertex are summed in a fixed order: the north-west cell's face 2,
// the north-east cell's faces 1 then 2, the south-west cell's faces 2 then 1, the south-east cell's face 1.
// That is the order a raster scatter of the cells gives (each cell adds to its vertices v00, v10, v11, v01 in
// turn); it decides the last bit of the sum, and it is the order proven in game. Faces outside the grid count
// as (0, 0, 1), added to z in one step.
void vertex_row(Frame& f, uint32_t vj, uint32_t vlo, uint32_t vhi) {
    Workspace& ws = *f.ws;
    const uint32_t a = f.g->a, b = f.g->b;
    const uint32_t slot = vj & 1u;
    if (ws.vert_tag[slot] == vj) {
        return;
    }
    ws.vert_tag[slot] = vj;
    float* __restrict ox = ws.verts[slot];
    float* __restrict oy = ox + a;
    float* __restrict oz = ox + 2 * static_cast<size_t>(a);
    const bool north = vj >= 1, south = vj + 1 < b;
    const size_t cells = a - 1;
    const uint32_t flo = vlo > 0 ? vlo - 1 : 0;
    const uint32_t fhi = vhi < a - 1 ? vhi : a - 2;
    const float* fn = north ? face_row(f, vj - 1, flo, fhi) : nullptr;
    const float* fs = south ? face_row(f, vj, flo, fhi) : nullptr;
    if (north && south) {
        // Every vertex column with a cell on each side has all six faces: no condition in the loop. When the
        // range holds no such column, lo is above hi and the loop does not run (a is at least 2).
        const uint32_t lo = vlo < 1 ? 1 : vlo;
        const uint32_t hi = vhi < a - 1 ? vhi : a - 2;
        const float* __restrict n1x = fn;
        const float* __restrict n1y = fn + cells;
        const float* __restrict n1z = fn + 2 * cells;
        const float* __restrict n2x = fn + 3 * cells;
        const float* __restrict n2y = fn + 4 * cells;
        const float* __restrict n2z = fn + 5 * cells;
        const float* __restrict s1x = fs;
        const float* __restrict s1y = fs + cells;
        const float* __restrict s1z = fs + 2 * cells;
        const float* __restrict s2x = fs + 3 * cells;
        const float* __restrict s2y = fs + 4 * cells;
        const float* __restrict s2z = fs + 5 * cells;
        for (uint32_t k = lo; k <= hi; ++k) {
            float x = n2x[k - 1];   // north-west cell, face 2
            x += n1x[k];            // north-east cell, face 1
            x += n2x[k];            //                  face 2
            x += s2x[k - 1];        // south-west cell, face 2
            x += s1x[k - 1];        //                  face 1
            x += s1x[k];            // south-east cell, face 1
            float y = n2y[k - 1];
            y += n1y[k];
            y += n2y[k];
            y += s2y[k - 1];
            y += s1y[k - 1];
            y += s1y[k];
            float z = n2z[k - 1];
            z += n1z[k];
            z += n2z[k];
            z += s2z[k - 1];
            z += s1z[k - 1];
            z += s1z[k];
            store_unit(x, y, z, ox, oy, oz, k);
        }
    }
    // The general case: the border columns, and every column of a border row.
    for (uint32_t k = vlo; k <= vhi; ++k) {
        if (north && south && k >= 1 && k + 1 < a) {
            continue;   // done above
        }
        const bool west = k >= 1, east = k + 1 < a;
        float n[3] = {0.0f, 0.0f, 0.0f};
        unsigned present = 0;
        if (north) {
            if (west) {
                const size_t c = k - 1;
                n[0] += fn[3 * cells + c]; n[1] += fn[4 * cells + c]; n[2] += fn[5 * cells + c];
                present += 1;
            }
            if (east) {
                n[0] += fn[k]; n[1] += fn[cells + k]; n[2] += fn[2 * cells + k];
                n[0] += fn[3 * cells + k]; n[1] += fn[4 * cells + k]; n[2] += fn[5 * cells + k];
                present += 2;
            }
        }
        if (south) {
            if (west) {
                const size_t c = k - 1;
                n[0] += fs[3 * cells + c]; n[1] += fs[4 * cells + c]; n[2] += fs[5 * cells + c];
                n[0] += fs[c]; n[1] += fs[cells + c]; n[2] += fs[2 * cells + c];
                present += 2;
            }
            if (east) {
                n[0] += fs[k]; n[1] += fs[cells + k]; n[2] += fs[2 * cells + k];
                present += 1;
            }
        }
        n[2] += static_cast<float>(6u - present);
        store_unit(n[0], n[1], n[2], ox, oy, oz, k);
    }
}

// The cell and the fractions of image row `r`: j, fy, 1 - fy.
struct RowInfo {
    uint32_t j;
    float    fy, omfy;
    bool     edge;   // on the last vertex row: the normal is (0, 0, 1)
};

RowInfo row_info(const Frame& f, uint32_t r) {
    const Geometry& g = *f.g;
    const float wy = f.ymax + static_cast<float>(r) * f.dy;
    const float v = g.origin_y - wy;
    RowInfo ri;
    ri.j = cell_index(v, f.ey, g.b);
    ri.fy = ((g.origin_y - static_cast<float>(ri.j) * g.cell_y) - wy) / g.cell_y;
    ri.omfy = 1.0f - ri.fy;
    ri.edge = ri.j + 1 >= g.b;
    return ri;
}

// The world x of image column `c` and the cell column it falls in: the one definition render_block and
// touched_rect both read, so what the render draws and what touched_rect says it touches cannot drift apart.
float column_wx(const Frame& f, uint32_t c) {
    return f.xmin + static_cast<float>(c) * f.dx;
}

uint32_t column_cell(const Frame& f, uint32_t c) {
    return cell_index(column_wx(f, c) - f.g->origin_x, f.ex, f.g->a);
}

// The columns cx0 to cx1 - 1 of rows y0 to y1 - 1.
void render_block(Frame& f, const ImageView& out, uint32_t cx0, uint32_t cx1, uint32_t y0, uint32_t y1) {
    Workspace& ws = *f.ws;
    const Geometry& g = *f.g;
    const Light& l = *f.l;
    const uint32_t a = g.a;
    const uint32_t n = cx1 - cx0;
    // The column table: the cell and the fractions of each column, the same for every row.
    uint32_t interior = n;   // columns with a cell to their east: a prefix, the cell index never decreases
    for (uint32_t k = 0; k < n; ++k) {
        const float wx = column_wx(f, cx0 + k);
        const uint32_t i = column_cell(f, cx0 + k);
        const float fx = (wx - (static_cast<float>(i) * g.cell_x + g.origin_x)) / g.cell_x;
        ws.col_cell[k] = i;
        ws.col_frac[k] = fx;
        ws.col_inv[k] = 1.0f - fx;
        if (i + 1 >= a && interior == n) {
            interior = k;
        }
    }
    const uint32_t vlo = ws.col_cell[0];
    const uint32_t vhi = ws.col_cell[n - 1] + 1 < a - 1 ? ws.col_cell[n - 1] + 1 : a - 1;
    for (unsigned t = 0; t < 3; ++t) {
        ws.face_tag[t] = kNoTag;
    }
    ws.vert_tag[0] = kNoTag;
    ws.vert_tag[1] = kNoTag;
    for (uint32_t r = y0; r < y1; ++r) {
        const RowInfo ri = row_info(f, r);
        uint8_t* o = out.base + static_cast<size_t>(r) * out.stride + static_cast<size_t>(cx0) * out.bpp;
        const uint32_t bpp = out.bpp;
        uint32_t k = 0;
        if (!ri.edge) {
            vertex_row(f, ri.j, vlo, vhi);
            vertex_row(f, ri.j + 1, vlo, vhi);
            const float* v0x = ws.verts[ri.j & 1u];
            const float* v0y = v0x + a;
            const float* v0z = v0x + 2 * static_cast<size_t>(a);
            const float* v1x = ws.verts[(ri.j + 1) & 1u];
            const float* v1y = v1x + a;
            const float* v1z = v1x + 2 * static_cast<size_t>(a);
            const float fy = ri.fy, omfy = ri.omfy;
            // Pass 1, the blend of the four vertex normals of each interior column (gathers: scalar).
            float* __restrict bx = ws.blend[0];
            float* __restrict by = ws.blend[1];
            float* __restrict bz = ws.blend[2];
            for (uint32_t c = 0; c < interior; ++c) {
                const size_t i = ws.col_cell[c];
                const float fx = ws.col_frac[c], omfx = ws.col_inv[c];
                bx[c] = blend_component(v0x[i], v0x[i + 1], v1x[i], v1x[i + 1], fx, omfx, fy, omfy);
                by[c] = blend_component(v0y[i], v0y[i + 1], v1y[i], v1y[i + 1], fx, omfx, fy, omfy);
                bz[c] = blend_component(v0z[i], v0z[i + 1], v1z[i], v1z[i + 1], fx, omfx, fy, omfy);
            }
            // Pass 2, the normaliser, the lighting and the quantisation, one texel after another with no
            // branch, so it can be vectorised.
            uint8_t* __restrict cr = ws.shade[0];
            uint8_t* __restrict cg = ws.shade[1];
            uint8_t* __restrict cb = ws.shade[2];
            const float d0 = l.direction[0], d1 = l.direction[1], d2 = l.direction[2];
            for (uint32_t c = 0; c < interior; ++c) {
                const float x = bx[c], y = by[c], z = bz[c];
                const float len = sqrt_f(x * x + y * y + z * z);
                const float inv = 1.0f / len;
                const bool  ok = len > 1e-6f;
                const float nx = ok ? x * inv : 0.0f, ny = ok ? y * inv : 0.0f, nz = ok ? z * inv : 0.0f;
                const float d = -(d0 * nx + d1 * ny + d2 * nz);
                cr[c] = light_channel(d, l.diffuse[0], l.ambient[0]);
                cg[c] = light_channel(d, l.diffuse[1], l.ambient[1]);
                cb[c] = light_channel(d, l.diffuse[2], l.ambient[2]);
            }
            for (; k < interior; ++k) {
                o[0] = cr[k];
                o[1] = cg[k];
                o[2] = cb[k];
                o += bpp;
            }
        }
        for (; k < n; ++k) {
            o[0] = f.up[0];
            o[1] = f.up[1];
            o[2] = f.up[2];
            o += bpp;
        }
    }
}

}  // namespace

size_t workspace_bytes(uint32_t a) {
    if (a < kMinVertices || a > kMaxVertices) {
        return 0;
    }
    const size_t floats = 6u * kChunkTexels + kChunkTexels * 3u / 4u + 3u * static_cast<size_t>(a - 1) * 6u +
                          2u * static_cast<size_t>(a) * 3u;
    return floats * 4u;
}

bool bind_workspace(Workspace* ws, void* memory, size_t bytes, uint32_t a) {
    const size_t need = workspace_bytes(a);
    if (ws == nullptr || memory == nullptr || need == 0 || bytes < need ||
        (reinterpret_cast<uintptr_t>(memory) & 3u) != 0) {
        return false;
    }
    uint32_t* p = static_cast<uint32_t*>(memory);
    Workspace w = {};
    w.col_cell = p;
    p += kChunkTexels;
    w.col_frac = reinterpret_cast<float*>(p);
    p += kChunkTexels;
    w.col_inv = reinterpret_cast<float*>(p);
    p += kChunkTexels;
    for (unsigned t = 0; t < 3; ++t) {
        w.blend[t] = reinterpret_cast<float*>(p);
        p += kChunkTexels;
    }
    for (unsigned t = 0; t < 3; ++t) {
        w.shade[t] = reinterpret_cast<uint8_t*>(p);
        p += kChunkTexels / 4u;
    }
    for (unsigned t = 0; t < 3; ++t) {
        w.faces[t] = reinterpret_cast<float*>(p);
        p += static_cast<size_t>(a - 1) * 6;
        w.face_tag[t] = kNoTag;
    }
    for (unsigned t = 0; t < 2; ++t) {
        w.verts[t] = reinterpret_cast<float*>(p);
        p += static_cast<size_t>(a) * 3;
        w.vert_tag[t] = kNoTag;
    }
    w.a = a;
    *ws = w;
    return true;
}

bool vertex_normal(const Geometry& g, const uint8_t* heights, Workspace* ws, uint32_t i, uint32_t j, float* out) {
    const Light unit_sun = {{0.0f, 0.0f, 0.0f}, {0.0f, 0.0f, 0.0f}, {0.0f, 0.0f, -1.0f}};
    if (check_inputs(g, unit_sun) != Refusal::None || heights == nullptr || out == nullptr || ws == nullptr ||
        ws->col_cell == nullptr || ws->a != g.a || i >= g.a || j >= g.b) {
        return false;
    }
    Frame f = {};
    init_frame(&f, g, heights, 1, 1, ws);
    ws->face_tag[0] = ws->face_tag[1] = ws->face_tag[2] = kNoTag;
    ws->vert_tag[0] = ws->vert_tag[1] = kNoTag;
    vertex_row(f, j, i, i);
    const float* n = ws->verts[j & 1u];
    out[0] = n[i];
    out[1] = n[g.a + i];
    out[2] = n[2 * static_cast<size_t>(g.a) + i];
    return true;
}

#ifdef CIV4CEF_TEST_BUILD
bool texel_normal(const Geometry& g, const uint8_t* heights, uint32_t sw, uint32_t sh, Workspace* ws, uint32_t c,
                  uint32_t r, float* out) {
    const Light unit_sun = {{0.0f, 0.0f, 0.0f}, {0.0f, 0.0f, 0.0f}, {0.0f, 0.0f, -1.0f}};
    if (check_inputs(g, unit_sun) != Refusal::None || heights == nullptr || out == nullptr || ws == nullptr ||
        ws->col_cell == nullptr || ws->a != g.a || sw == 0 || sh == 0 || c >= sw || r >= sh) {
        return false;
    }
    Frame f = {};
    init_frame(&f, g, heights, sw, sh, ws);
    const RowInfo ri = row_info(f, r);
    const uint32_t i = column_cell(f, c);
    if (ri.edge || i + 1 >= g.a) {
        out[0] = 0.0f;
        out[1] = 0.0f;
        out[2] = 1.0f;
        return true;
    }
    const float wx = column_wx(f, c);
    const float fx = (wx - (static_cast<float>(i) * g.cell_x + g.origin_x)) / g.cell_x;
    const float omfx = 1.0f - fx;
    ws->face_tag[0] = ws->face_tag[1] = ws->face_tag[2] = kNoTag;
    ws->vert_tag[0] = ws->vert_tag[1] = kNoTag;
    vertex_row(f, ri.j, i, i + 1);
    vertex_row(f, ri.j + 1, i, i + 1);
    const float* v0 = ws->verts[ri.j & 1u];
    const float* v1 = ws->verts[(ri.j + 1) & 1u];
    const size_t a = g.a;
    for (unsigned k = 0; k < 3; ++k) {
        const size_t o = k * a + i;
        out[k] = blend_component(v0[o], v0[o + 1], v1[o], v1[o + 1], fx, omfx, ri.fy, ri.omfy);
    }
    normalise3(out);
    return true;
}
#endif

RenderResult render(const Geometry& g, const Light& l, const uint8_t* heights, uint32_t sw, uint32_t sh,
                    Workspace* ws, const ImageView& out, const Rect& rect) {
    if (check_inputs(g, l) != Refusal::None) {
        return RenderResult::BadInputs;
    }
    if (heights == nullptr) {
        return RenderResult::BadHeights;
    }
    if (sw == 0 || sh == 0 || static_cast<uint64_t>(sw) * sh > kMaxImageTexels || !view_fits(out, sw, sh)) {
        return RenderResult::BadImage;
    }
    if (rect.x0 > rect.x1 || rect.y0 > rect.y1 || rect.x1 > sw || rect.y1 > sh) {
        return RenderResult::BadRect;
    }
    if (ws == nullptr || ws->col_cell == nullptr || ws->a != g.a) {
        return RenderResult::BadWorkspace;
    }
    if (rect.x0 == rect.x1 || rect.y0 == rect.y1) {
        return RenderResult::Ok;
    }
    Frame f = {};
    init_frame(&f, g, heights, sw, sh, ws);
    f.l = &l;
    const float up[3] = {0.0f, 0.0f, 1.0f};
    shade(l, up, f.up);
    for (uint32_t x = rect.x0; x < rect.x1; x += kChunkTexels) {
        const uint32_t x1 = rect.x1 - x < kChunkTexels ? rect.x1 : x + kChunkTexels;
        render_block(f, out, x, x1, rect.y0, rect.y1);
    }
    return RenderResult::Ok;
}

Rect touched_rect(const Geometry& g, uint32_t sw, uint32_t sh, uint32_t hx0, uint32_t hy0, uint32_t hx1,
                  uint32_t hy1) {
    Frame f = {};
    init_frame(&f, g, nullptr, sw, sh, nullptr);
    // A texel in cell (i, j) reads the normals of vertices i to i+1 and j to j+1, each of which reads the
    // heights one vertex around it: heights i-1 to i+2 across and j-1 to j+2 down. So it is touched when
    // i + 2 >= hx0 and i - 1 <= hx1 (and the same down). Both the cell column of a texel column and the cell
    // row of a texel row never decrease, so the touched texels are one run of columns and one run of rows.
    Rect r = {0, 0, 0, 0};
    bool found = false;
    for (uint32_t c = 0; c < sw; ++c) {
        const uint64_t i = column_cell(f, c);
        if (i + 2 < hx0) {
            continue;
        }
        if (i > static_cast<uint64_t>(hx1) + 1) {
            break;
        }
        if (!found) {
            r.x0 = c;
            found = true;
        }
        r.x1 = c + 1;
    }
    if (!found) {
        return Rect{0, 0, 0, 0};
    }
    found = false;
    for (uint32_t row = 0; row < sh; ++row) {
        const uint64_t j = row_info(f, row).j;
        if (j + 2 < hy0) {
            continue;
        }
        if (j > static_cast<uint64_t>(hy1) + 1) {
            break;
        }
        if (!found) {
            r.y0 = row;
            found = true;
        }
        r.y1 = row + 1;
    }
    if (!found) {
        return Rect{0, 0, 0, 0};
    }
    return r;
}

}  // namespace minimap
}  // namespace civ4cef

// tests/minimap/lightmap_oracle.h
//
// Purpose: what the lightmap tests compare the core against, written independently of it: synthetic heightfields,
//          a double-precision model of the engine's sampler built from the geometry (the face normals come from
//          the triangles' own vertices by a cross product, not from the component formulas the core uses),
//          the comparison statistics in the report format of the loader's A/B diagnostic, and the plus or minus
//          1 per byte, 99.9 percent exact tolerance of FIX-001 Verification item 2, written as literals so a
//          changed constant in the core cannot change the test. Hosted test code (standard library allowed);
//          no engine byte appears anywhere: every field is synthetic.
//
//          What this is not (review F7): independent evidence of what the engine does. The model was written
//          in the same session as the core and from the same findings document, so a shared misreading of
//          docs/minimap-engine-findings.md would pass both. It does catch the other diagonal, the row
//          direction and the origin corner (the tests have a mutant for each), and the in-game A/B runs of
//          2026-12-01 (0 of 3,484,800 bytes differ at 132 by 88; 9 of 10,027,008, each by 1, at 256 by 204)
//          are the independent part: they recorded counts, not texels, so no literal expected texel can be
//          taken from them, and the report-format fixtures in test_lightmap.cpp carry those counts.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_TESTS_MINIMAP_LIGHTMAP_ORACLE_H
#define CIV4CEF_TESTS_MINIMAP_LIGHTMAP_ORACLE_H

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include <vector>

#include "modules/minimap/core/lightmap.h"
#include "vendor/loader/tests/native/testkit.h"

namespace lmtest {

using civ4cef::minimap::Geometry;
using civ4cef::minimap::ImageView;
using civ4cef::minimap::Light;
using civ4cef::minimap::Rect;
using civ4cef::minimap::Workspace;

// ---- inputs

// Geometry with the node origin at the north-west corner (-ex/2, +ey/2), as the engine's is.
inline Geometry make_geom(uint32_t a, uint32_t b, float cx, float cy, float hs) {
    const float ex = static_cast<float>(a - 1) * cx, ey = static_cast<float>(b - 1) * cy;
    return Geometry{a, b, cx, cy, hs, ex * -0.5f, ey * 0.5f};
}

// The sun straight down; ambient and diffuse chosen so the three channels differ: a flat field is
// trunc(255 * 0.375) = 95 in red and green and trunc(255 * 0.5625) = 143 in blue.
inline Light make_light() {
    return Light{{0.25f, 0.5f, 0.125f}, {0.5f, 0.25f, 1.0f}, {0.0f, 0.0f, -1.0f}};
}

// A slanted sun, about unit length, like the one the diagnostic runs read.
inline Light slanted_light() {
    return Light{{0.3f, 0.3f, 0.3f}, {0.95f, 0.95f, 0.95f}, {-0.567f, 0.434f, -0.700f}};
}

// ---- synthetic heightfields (a * b bytes, row-major, stride a; row 0 is the northern row)

inline std::vector<uint8_t> field_flat(uint32_t a, uint32_t b, uint8_t v) {
    return std::vector<uint8_t>(static_cast<size_t>(a) * b, v);
}

// Rising to the east: height = step * column (saturating at 255).
inline std::vector<uint8_t> field_ramp_x(uint32_t a, uint32_t b, unsigned step) {
    std::vector<uint8_t> h(static_cast<size_t>(a) * b);
    for (uint32_t j = 0; j < b; ++j) {
        for (uint32_t i = 0; i < a; ++i) {
            const unsigned v = step * i;
            h[static_cast<size_t>(j) * a + i] = static_cast<uint8_t>(v > 255 ? 255 : v);
        }
    }
    return h;
}

inline std::vector<uint8_t> field_spike(uint32_t a, uint32_t b, uint32_t sx, uint32_t sy, uint8_t v) {
    std::vector<uint8_t> h(static_cast<size_t>(a) * b, 0);
    h[static_cast<size_t>(sy) * a + sx] = v;
    return h;
}

inline std::vector<uint8_t> field_checker(uint32_t a, uint32_t b, uint8_t hi) {
    std::vector<uint8_t> h(static_cast<size_t>(a) * b);
    for (uint32_t j = 0; j < b; ++j) {
        for (uint32_t i = 0; i < a; ++i) {
            h[static_cast<size_t>(j) * a + i] = ((i + j) & 1u) != 0 ? hi : 0;
        }
    }
    return h;
}

// A fixed-seed xorshift sequence, so the "random" fields are the same on every run and every machine.
struct Rng {
    uint32_t s;
    explicit Rng(uint32_t seed) : s(seed != 0 ? seed : 1u) {}
    uint32_t next() {
        s ^= s << 13;
        s ^= s >> 17;
        s ^= s << 5;
        return s;
    }
};

inline std::vector<uint8_t> field_noise(uint32_t a, uint32_t b, uint32_t seed) {
    Rng r(seed);
    std::vector<uint8_t> h(static_cast<size_t>(a) * b);
    for (size_t k = 0; k < h.size(); ++k) {
        h[k] = static_cast<uint8_t>(r.next() & 255u);
    }
    return h;
}

// Mostly flat terrain with a scatter of cliffs (a like the real maps: ocean and land).
inline std::vector<uint8_t> field_patchy(uint32_t a, uint32_t b, uint32_t seed) {
    Rng r(seed);
    std::vector<uint8_t> h(static_cast<size_t>(a) * b, 60);
    for (size_t k = 0; k < h.size(); ++k) {
        if (r.next() % 9u == 0) {
            h[k] = static_cast<uint8_t>(r.next() & 255u);
        }
    }
    return h;
}

// ---- the double-precision model

struct V3 {
    double x, y, z;
};

inline V3 sub(V3 p, V3 q) { return V3{p.x - q.x, p.y - q.y, p.z - q.z}; }
inline V3 add(V3 p, V3 q) { return V3{p.x + q.x, p.y + q.y, p.z + q.z}; }
inline V3 cross(V3 p, V3 q) {
    return V3{p.y * q.z - p.z * q.y, p.z * q.x - p.x * q.z, p.x * q.y - p.y * q.x};
}

// A vector scaled to unit length, or zero at a length of 1e-6 or less (the engine's normaliser).
inline V3 unit(V3 v) {
    const double len = sqrt(v.x * v.x + v.y * v.y + v.z * v.z);
    if (!(len > 1e-6)) {
        return V3{0, 0, 0};
    }
    return V3{v.x / len, v.y / len, v.z / len};
}

// Grid coordinates of a vertex of a cell, as the model sees the triangles.
struct Corner {
    int i, j;
};

// The upward unit normal of the triangle (p, q, r) of grid corners: the vertices are placed in the world as
// (i * cx, -j * cy, height * hs), so vertex rows run south, and the cross product is flipped to face up.
inline V3 triangle_normal(const Geometry& g, const std::vector<uint8_t>& h, Corner p, Corner q, Corner r) {
    const auto at = [&](Corner c) {
        return V3{c.i * static_cast<double>(g.cell_x), -c.j * static_cast<double>(g.cell_y),
                  static_cast<double>(h[static_cast<size_t>(c.j) * g.a + static_cast<size_t>(c.i)]) *
                      static_cast<double>(g.height_scale)};
    };
    V3 n = cross(sub(at(q), at(p)), sub(at(r), at(p)));
    if (n.z < 0) {
        n = V3{-n.x, -n.y, -n.z};
    }
    return unit(n);
}

inline bool has_corner(const Corner* c, Corner v) {
    for (int k = 0; k < 3; ++k) {
        if (c[k].i == v.i && c[k].j == v.j) {
            return true;
        }
    }
    return false;
}

// The model's vertex normal: of the four cells around the vertex, the faces that contain it, with a face of a
// cell outside the grid counting as (0, 0, 1). `stock_diagonal` false gives the other split (from (i, j) to
// (i+1, j+1)), as a negative control.
inline V3 model_vertex_normal(const Geometry& g, const std::vector<uint8_t>& h, int vi, int vj,
                              bool stock_diagonal = true) {
    V3 sum{0, 0, 0};
    for (int cj = vj - 1; cj <= vj; ++cj) {
        for (int ci = vi - 1; ci <= vi; ++ci) {
            const Corner v00{ci, cj}, v10{ci + 1, cj}, v01{ci, cj + 1}, v11{ci + 1, cj + 1};
            // The stock split runs from v10 to v01; the other one from v00 to v11.
            const Corner f[2][3] = {
                {v00, v10, stock_diagonal ? v01 : v11},
                {stock_diagonal ? v10 : v00, v11, v01},
            };
            const bool inside = ci >= 0 && cj >= 0 && ci + 1 < static_cast<int>(g.a) && cj + 1 < static_cast<int>(g.b);
            for (int k = 0; k < 2; ++k) {
                if (!has_corner(f[k], Corner{vi, vj})) {
                    continue;
                }
                sum = add(sum, inside ? triangle_normal(g, h, f[k][0], f[k][1], f[k][2]) : V3{0, 0, 1});
            }
        }
    }
    return unit(sum);
}

// The model of the engine's sampler for the texel at world (wx, wy): the unit normal, in double precision, formed from first
// principles (the model's own six-face sum and bilinear blend; no code of the module).
inline V3 model_texel_normal(const Geometry& g, const std::vector<uint8_t>& h, double wx, double wy,
                             bool stock_diagonal = true) {
    const double ex = (g.a - 1.0) * g.cell_x, ey = (g.b - 1.0) * g.cell_y;
    const double u = wx - g.origin_x, v = g.origin_y - wy;
    const long i = u < 0 ? 0 : (u > ex ? static_cast<long>(g.a) - 1 : static_cast<long>(floor(u / ex * (g.a - 1.0))));
    const long j = v < 0 ? 0 : (v > ey ? static_cast<long>(g.b) - 1 : static_cast<long>(floor(v / ey * (g.b - 1.0))));
    V3 n{0, 0, 1};
    if (i + 1 < static_cast<long>(g.a) && j + 1 < static_cast<long>(g.b)) {
        const double fx = (wx - (g.origin_x + static_cast<double>(i) * g.cell_x)) / g.cell_x;
        const double fy = ((g.origin_y - static_cast<double>(j) * g.cell_y) - wy) / g.cell_y;
        const V3 n00 = model_vertex_normal(g, h, static_cast<int>(i), static_cast<int>(j), stock_diagonal);
        const V3 n10 = model_vertex_normal(g, h, static_cast<int>(i) + 1, static_cast<int>(j), stock_diagonal);
        const V3 n01 = model_vertex_normal(g, h, static_cast<int>(i), static_cast<int>(j) + 1, stock_diagonal);
        const V3 n11 = model_vertex_normal(g, h, static_cast<int>(i) + 1, static_cast<int>(j) + 1, stock_diagonal);
        const V3 top{n00.x * (1 - fx) + n10.x * fx, n00.y * (1 - fx) + n10.y * fx, n00.z * (1 - fx) + n10.z * fx};
        const V3 bot{n01.x * (1 - fx) + n11.x * fx, n01.y * (1 - fx) + n11.y * fx, n01.z * (1 - fx) + n11.z * fx};
        n = unit(V3{top.x * (1 - fy) + bot.x * fy, top.y * (1 - fy) + bot.y * fy, top.z * (1 - fy) + bot.z * fy});
    }
    return n;
}

// The model's three bytes for the texel at world (wx, wy).
inline void model_texel(const Geometry& g, const Light& l, const std::vector<uint8_t>& h, double wx, double wy,
                        bool stock_diagonal, uint8_t* rgb) {
    const V3 n = model_texel_normal(g, h, wx, wy, stock_diagonal);
    const double d = -(l.direction[0] * n.x + l.direction[1] * n.y + l.direction[2] * n.z);
    for (int k = 0; k < 3; ++k) {
        double c = 0.5 * (d * l.diffuse[k] + l.ambient[k]);
        c = c < 0 ? 0 : (c > 1 ? 1 : c);
        rgb[k] = static_cast<uint8_t>(floor(255.0 * c));
    }
}

// The model of the whole image of sw by sh texels: texel (c, r) is at (xmin + c * dx, ymax + r * dy).
inline std::vector<uint8_t> model_image(const Geometry& g, const Light& l, const std::vector<uint8_t>& h,
                                        uint32_t sw, uint32_t sh, bool stock_diagonal = true) {
    const double ex = (g.a - 1.0) * g.cell_x, ey = (g.b - 1.0) * g.cell_y;
    std::vector<uint8_t> img(static_cast<size_t>(sw) * sh * 3);
    for (uint32_t r = 0; r < sh; ++r) {
        for (uint32_t c = 0; c < sw; ++c) {
            model_texel(g, l, h, -ex / 2 + c * (ex / sw), ey / 2 + r * (-ey / sh), stock_diagonal,
                        img.data() + (static_cast<size_t>(r) * sw + c) * 3);
        }
    }
    return img;
}

// ---- running the core

// The packed RGB image of a full render; fails the calling test if the core refuses.
inline std::vector<uint8_t> render_rgb(const Geometry& g, const Light& l, const std::vector<uint8_t>& h,
                                       uint32_t sw, uint32_t sh) {
    std::vector<uint8_t> ws_mem(civ4cef::minimap::workspace_bytes(g.a), 0xA5);
    Workspace ws;
    TK_CHECK(civ4cef::minimap::bind_workspace(&ws, ws_mem.data(), ws_mem.size(), g.a));
    std::vector<uint8_t> img(static_cast<size_t>(sw) * sh * 3, 0xEE);
    const ImageView v = {img.data(), static_cast<size_t>(sw) * 3, 3, img.size()};
    TK_CHECK(civ4cef::minimap::render(g, l, h.data(), sw, sh, &ws, v, Rect{0, 0, sw, sh}) ==
             civ4cef::minimap::RenderResult::Ok);
    return img;
}

// ---- the comparison, in the report format of the A/B diagnostic

struct Diff {
    uint64_t bytes = 0, unequal = 0;
    unsigned max[3] = {0, 0, 0};
    uint32_t worst_x = 0, worst_y = 0;
    unsigned worst_ch = 0, worst_diff = 0;
    uint32_t stock = 0, ours = 0;
};

inline Diff diff_images(const std::vector<uint8_t>& stock, const std::vector<uint8_t>& ours, uint32_t sw,
                        uint32_t sh) {
    Diff d;
    for (uint32_t y = 0; y < sh; ++y) {
        for (uint32_t x = 0; x < sw; ++x) {
            const uint8_t* s = stock.data() + (static_cast<size_t>(y) * sw + x) * 3;
            const uint8_t* o = ours.data() + (static_cast<size_t>(y) * sw + x) * 3;
            for (unsigned k = 0; k < 3; ++k) {
                ++d.bytes;
                if (s[k] == o[k]) {
                    continue;
                }
                ++d.unequal;
                const unsigned diff = s[k] > o[k] ? s[k] - o[k] : o[k] - s[k];
                d.max[k] = diff > d.max[k] ? diff : d.max[k];
                if (diff > d.worst_diff) {
                    d.worst_diff = diff;
                    d.worst_x = x;
                    d.worst_y = y;
                    d.worst_ch = k;
                    d.stock = (static_cast<uint32_t>(s[0]) << 16) | (static_cast<uint32_t>(s[1]) << 8) | s[2];
                    d.ours = (static_cast<uint32_t>(o[0]) << 16) | (static_cast<uint32_t>(o[1]) << 8) | o[2];
                }
            }
        }
    }
    return d;
}

// One line in the loader's A/B diagnostic format (`diag-ab n=.. w=.. h=.. bytes=.. unequal=.. max_r=.. max_g=..
// max_b=.. worst_x=.. worst_y=.. worst_ch=.. worst_diff=.. stock=0x.. ours=0x.. tolerance=..`).
inline void format_ab_line(const Diff& d, uint32_t w, uint32_t h, char* out, size_t cap) {
    snprintf(out, cap,
             "diag-ab n=1 w=%u h=%u bytes=%llu unequal=%llu max_r=%u max_g=%u max_b=%u worst_x=%u worst_y=%u "
             "worst_ch=%c worst_diff=%u stock=0x%06x ours=0x%06x tolerance=x",
             w, h, static_cast<unsigned long long>(d.bytes), static_cast<unsigned long long>(d.unequal), d.max[0],
             d.max[1], d.max[2], d.worst_x, d.worst_y, "rgb"[d.worst_ch], d.worst_diff, d.stock, d.ours);
}

// The value of ` key=` in a line, as a decimal; false when the key is absent or not a number.
inline bool line_value(const char* line, const char* key, uint64_t* out) {
    char pat[32];
    snprintf(pat, sizeof pat, " %s=", key);
    const char* at = strstr(line, pat);
    if (at == nullptr) {
        return false;
    }
    at += strlen(pat);
    if (*at < '0' || *at > '9') {
        return false;
    }
    uint64_t v = 0;
    while (*at >= '0' && *at <= '9') {
        v = v * 10 + static_cast<uint64_t>(*at - '0');
        ++at;
    }
    *out = v;
    return true;
}

// FIX-001 Verification item 2: every byte within plus or minus 1, and at least 99.9 percent of the bytes exactly
// equal. The numbers are literals here on purpose. Reads the figures out of an A/B report line.
inline bool line_within_tolerance(const char* line) {
    uint64_t bytes = 0, unequal = 0, mr = 0, mg = 0, mb = 0;
    if (!line_value(line, "bytes", &bytes) || !line_value(line, "unequal", &unequal) ||
        !line_value(line, "max_r", &mr) || !line_value(line, "max_g", &mg) || !line_value(line, "max_b", &mb) ||
        bytes == 0) {
        return false;
    }
    return mr <= 1 && mg <= 1 && mb <= 1 && unequal * 1000u <= bytes;
}

}  // namespace lmtest

#endif  // CIV4CEF_TESTS_MINIMAP_LIGHTMAP_ORACLE_H

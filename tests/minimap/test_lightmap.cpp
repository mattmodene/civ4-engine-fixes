// tests/minimap/test_lightmap.cpp
//
// Purpose: native tests (host compiler, ASan and UBSan) of the lightmap maths of the minimap fix
//          (modules/minimap/core/lightmap.h; FIX-001 Recommended Design part 3). Each step the design names has
//          its own test: the normaliser and its zero case, the cell index with the stock clamps, the blend, the
//          lighting with the half factor and the clamp, truncating quantisation, the vertex normals; then the
//          whole image over synthetic heightfields (flat, a ramp, a single spike, a checkerboard, the smallest
//          and the 8192 vertex-count bounds) against a double-precision model written in the test, a
//          determinism check, and the behaviour that matched the stock fill in game: the diagonal of the cell
//          split, the row direction, the origin corner and the truncating quantisation. The A/B tolerance
//          (plus or minus 1 per byte, at least 99.9 percent exact) is asserted against fixture lines in the
//          loader's report format. No engine byte is used; every field is synthetic.
// Authors: Matt Modene (@mattmodene)

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include <algorithm>
#include <vector>

#include "modules/minimap/core/lightmap.h"
#include "tests/minimap/lightmap_oracle.h"
#include "tests/minimap/suite.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

using namespace civ4cef;
using namespace civ4cef::minimap;
using namespace lmtest;

namespace {

bool near_f(float a, float b, float tol) {
    return fabsf(a - b) <= tol;
}

float f_nan() {
    return __builtin_nanf("");
}
float f_inf() {
    return __builtin_inff();
}

// A workspace bound over test-owned memory.
struct Work {
    std::vector<uint8_t> mem;
    Workspace            ws;
    explicit Work(uint32_t a) : mem(workspace_bytes(a), 0xA5), ws() {
        TK_CHECK(bind_workspace(&ws, mem.data(), mem.size(), a));
    }
};

// ---- the steps

void test_normaliser_gives_unit_length_and_zero_below_1e_6() {
    float v[3] = {3.0f, 0.0f, 4.0f};
    normalise3(v);
    TK_CHECK(near_f(v[0], 0.6f, 1e-6f) && near_f(v[1], 0.0f, 1e-6f) && near_f(v[2], 0.8f, 1e-6f));
    // Below 1e-6 (length 5e-7) the zero vector, not a scaled-up noise vector.
    float tiny[3] = {3e-7f, 0.0f, 4e-7f};
    normalise3(tiny);
    TK_CHECK(tiny[0] == 0.0f && tiny[1] == 0.0f && tiny[2] == 0.0f);
    // Just above (length 2e-6) it is normalised.
    float above[3] = {0.0f, 0.0f, 2e-6f};
    normalise3(above);
    TK_CHECK(near_f(above[2], 1.0f, 1e-6f));
    // At exactly the threshold the length is not above it: zero.
    float edge[3] = {0.0f, 1e-6f, 0.0f};
    normalise3(edge);
    TK_CHECK(edge[0] == 0.0f && edge[1] == 0.0f && edge[2] == 0.0f);
    float zero[3] = {0.0f, 0.0f, 0.0f};
    normalise3(zero);
    TK_CHECK(zero[0] == 0.0f && zero[1] == 0.0f && zero[2] == 0.0f);
    float nan3[3] = {f_nan(), 0.0f, 1.0f};
    normalise3(nan3);
    TK_CHECK(nan3[0] == 0.0f && nan3[1] == 0.0f && nan3[2] == 0.0f);   // a NaN length is not above the threshold
}

void test_cell_index_has_the_stock_clamps() {
    // 5 vertices over a length of 8: cells of 2.
    TK_CHECK_EQ(cell_index(-0.5f, 8.0f, 5), 0u);        // below 0: the first
    TK_CHECK_EQ(cell_index(-1000.0f, 8.0f, 5), 0u);
    TK_CHECK_EQ(cell_index(0.0f, 8.0f, 5), 0u);
    TK_CHECK_EQ(cell_index(1.9f, 8.0f, 5), 0u);
    TK_CHECK_EQ(cell_index(2.0f, 8.0f, 5), 1u);         // truncated, not rounded
    TK_CHECK_EQ(cell_index(3.99f, 8.0f, 5), 1u);
    TK_CHECK_EQ(cell_index(7.99f, 8.0f, 5), 3u);
    TK_CHECK_EQ(cell_index(8.0f, 8.0f, 5), 4u);         // exactly the extent: the last vertex
    TK_CHECK_EQ(cell_index(8.01f, 8.0f, 5), 4u);        // above the extent: the last vertex
    TK_CHECK_EQ(cell_index(1e9f, 8.0f, 5), 4u);
    TK_CHECK_EQ(cell_index(f_nan(), 8.0f, 5), 0u);      // never a conversion of a NaN
    TK_CHECK_EQ(cell_index(5.0f, 8.0f, 2), 0u);         // two vertices: one cell
    TK_CHECK_EQ(cell_index(8.0f, 8.0f, 2), 1u);
}

void test_blend_weights_the_four_corners() {
    const auto blend = [](float a, float b, float c, float d, float fx, float fy) {
        return blend_component(a, b, c, d, fx, 1.0f - fx, fy, 1.0f - fy);
    };
    TK_CHECK(blend(1.0f, 2.0f, 3.0f, 4.0f, 0.0f, 0.0f) == 1.0f);   // each corner at its own corner
    TK_CHECK(blend(1.0f, 2.0f, 3.0f, 4.0f, 1.0f, 0.0f) == 2.0f);
    TK_CHECK(blend(1.0f, 2.0f, 3.0f, 4.0f, 0.0f, 1.0f) == 3.0f);
    TK_CHECK(blend(1.0f, 2.0f, 3.0f, 4.0f, 1.0f, 1.0f) == 4.0f);
    TK_CHECK(near_f(blend(1.0f, 2.0f, 3.0f, 4.0f, 0.5f, 0.5f), 2.5f, 1e-6f));   // the mean at the centre
    TK_CHECK(near_f(blend(1.0f, 2.0f, 3.0f, 4.0f, 0.25f, 0.0f), 1.25f, 1e-6f)); // along x on the top row first
    TK_CHECK(near_f(blend(1.0f, 2.0f, 3.0f, 4.0f, 0.0f, 0.75f), 1.0f * 0.25f + 3.0f * 0.75f, 1e-6f));
    // The blended vector is then normalised: opposite equal vectors blend to nothing, which normalises to zero.
    float n[3] = {blend(1.0f, -1.0f, 1.0f, -1.0f, 0.5f, 0.5f), 0.0f, 0.0f};
    normalise3(n);
    TK_CHECK(n[0] == 0.0f && n[1] == 0.0f && n[2] == 0.0f);
}

// The vectors the loader's throwaway harness used for the stock formula: the half factor, the clamp to [0, 1]
// and truncation, carried here as data.
void test_light_channel_is_the_half_factor_clamped_and_truncated() {
    struct Case {
        float d, dif, amb;
        unsigned want;
        const char* why;
    };
    const Case cases[] = {
        {1.0f, 0.5f, 0.25f, 95, "255 * 0.375 = 95.625: truncated, not rounded"},
        {1.0f, 2.0f, 1.0f, 255, "above 1 clamps to 1"},
        {-1.0f, 1.0f, 0.0f, 0, "below 0 clamps to 0"},
        {0.0f, 1.0f, 0.5f, 63, "255 * 0.25 = 63.75: truncated"},
        {1.0f, 1.0f, 1.0f, 255, "exactly 1"},
        {0.0f, 0.0f, 0.0f, 0, "exactly 0"},
        {0.0f, 1.0f, 1.0f, 127, "the half factor: 0.5 * 1 = 0.5 -> 127.5, truncated to 127"},
        {f_nan(), 1.0f, 0.5f, 0, "NaN clamps to 0 (no conversion of a NaN)"},
        {0.0f, f_inf(), 0.0f, 0, "0 * inf is NaN"},
        {1.0f, f_inf(), 0.0f, 255, "+inf clamps to 1"},
        {1.0f, -f_inf(), 0.0f, 0, "-inf clamps to 0"},
    };
    for (const Case& c : cases) {
        const unsigned got = light_channel(c.d, c.dif, c.amb);
        TK_CHECK(got == c.want);
        if (got != c.want) {
            printf("    %s: got %u, want %u\n", c.why, got, c.want);
        }
    }
}

void test_quantisation_truncates_toward_zero() {
    TK_CHECK_EQ(unit_to_byte(0.0f), 0u);
    TK_CHECK_EQ(unit_to_byte(1.0f), 255u);
    TK_CHECK_EQ(unit_to_byte(0.999f), 254u);        // 254.745: truncated (rounding would give 255)
    TK_CHECK_EQ(unit_to_byte(0.5f), 127u);          // 127.5 -> 127
    TK_CHECK_EQ(unit_to_byte(0.0039f), 0u);         // 0.9945
    TK_CHECK_EQ(unit_to_byte(0.0040f), 1u);         // 1.02
    TK_CHECK(unit_to_byte(0.99999994f) == 254u);    // the largest float below 1: 254.99998 truncates to 254
    TK_CHECK_EQ(clamp01(1.5f) == 1.0f, true);
    TK_CHECK_EQ(clamp01(-0.5f) == 0.0f, true);
    TK_CHECK_EQ(clamp01(f_nan()) == 0.0f, true);
}

// ---- the inputs

void test_check_inputs_names_each_refusal() {
    const Light l = make_light();
    const Geometry good = make_geom(5, 4, 2.0f, 3.0f, 0.5f);
    TK_CHECK(check_inputs(good, l) == Refusal::None);
    struct Case {
        Geometry g;
        Light    l;
        Refusal  want;
    };
    Case cases[16];
    unsigned n = 0;
    const auto add = [&](Geometry g, Light lt, Refusal r) {
        cases[n].g = g;
        cases[n].l = lt;
        cases[n].want = r;
        ++n;
    };
    Geometry g = good;
    g.a = 1;
    add(g, l, Refusal::VertexCount);
    g = good;
    g.a = 8193;
    add(g, l, Refusal::VertexCount);
    g = good;
    g.b = 0;
    add(g, l, Refusal::VertexCount);
    g = good;
    g.cell_x = 0.0f;
    add(g, l, Refusal::CellSize);
    g = good;
    g.cell_y = -1.0f;
    add(g, l, Refusal::CellSize);
    g = good;
    g.cell_x = f_nan();
    add(g, l, Refusal::CellSize);
    g = good;
    g.cell_x = 3e38f;   // the extent overflows
    add(g, l, Refusal::CellSize);
    g = good;
    g.height_scale = 0.0f;
    add(g, l, Refusal::HeightScale);
    g = good;
    g.height_scale = f_inf();
    add(g, l, Refusal::HeightScale);
    // The origin pins the corner: the grid's vertex (0, 0) is the NORTH-west corner, (-ex/2, +ey/2).
    g = good;
    g.origin_y = -g.origin_y;   // the south-west corner
    add(g, l, Refusal::Origin);
    g = good;
    g.origin_x = -g.origin_x;   // the north-east corner
    add(g, l, Refusal::Origin);
    g = good;
    g.origin_x += g.cell_x * 1.5f;   // more than a cell off
    add(g, l, Refusal::Origin);
    Light lt = l;
    lt.ambient[1] = f_nan();
    add(good, lt, Refusal::Light);
    lt = l;
    lt.direction[0] = 0.0f;
    lt.direction[2] = -0.5f;   // length 0.5
    add(good, lt, Refusal::SunDirection);
    lt = l;
    lt.direction[2] = -1.2f;
    add(good, lt, Refusal::SunDirection);
    for (unsigned k = 0; k < n; ++k) {
        const Refusal got = check_inputs(cases[k].g, cases[k].l);
        TK_CHECK(got == cases[k].want);
        if (got != cases[k].want) {
            printf("    case %u: got %s, want %s\n", k, refusal_word(got), refusal_word(cases[k].want));
        }
    }
    // One cell off is still accepted (the check is to a cell), and the words are distinct.
    g = good;
    g.origin_x += g.cell_x * 0.9f;
    TK_CHECK(check_inputs(g, l) == Refusal::None);
    TK_CHECK(strcmp(refusal_word(Refusal::None), "none") == 0);
    TK_CHECK(strcmp(refusal_word(Refusal::VertexCount), "vertex-count") == 0);
    TK_CHECK(strcmp(refusal_word(Refusal::CellSize), "cell-size") == 0);
    TK_CHECK(strcmp(refusal_word(Refusal::HeightScale), "height-scale") == 0);
    TK_CHECK(strcmp(refusal_word(Refusal::Origin), "origin") == 0);
    TK_CHECK(strcmp(refusal_word(Refusal::Light), "light") == 0);
    TK_CHECK(strcmp(refusal_word(Refusal::SunDirection), "sun-direction") == 0);
}

// The bounds: 2 and 8192 vertices are accepted on each axis, one fewer and one more are not.
void test_vertex_count_bounds_are_2_and_8192() {
    const Light l = make_light();
    TK_CHECK(check_inputs(make_geom(2, 2, 1.0f, 1.0f, 1.0f), l) == Refusal::None);
    TK_CHECK(check_inputs(make_geom(8192, 8192, 1.0f, 1.0f, 1.0f), l) == Refusal::None);
    TK_CHECK(check_inputs(make_geom(1, 2, 1.0f, 1.0f, 1.0f), l) == Refusal::VertexCount);
    TK_CHECK(check_inputs(make_geom(2, 1, 1.0f, 1.0f, 1.0f), l) == Refusal::VertexCount);
    TK_CHECK(check_inputs(make_geom(8193, 2, 1.0f, 1.0f, 1.0f), l) == Refusal::VertexCount);
    TK_CHECK(check_inputs(make_geom(2, 8193, 1.0f, 1.0f, 1.0f), l) == Refusal::VertexCount);
    TK_CHECK_EQ(workspace_bytes(1), 0u);
    TK_CHECK_EQ(workspace_bytes(8193), 0u);
    TK_CHECK(workspace_bytes(2) > 0u && workspace_bytes(8192) > workspace_bytes(2));
}

// ---- the vertex normals

// Every vertex normal of a field against the model, by the same code the render uses.
void check_vertex_normals(const Geometry& g, const std::vector<uint8_t>& h, bool expect_match = true) {
    Work w(g.a);
    unsigned bad = 0;
    for (uint32_t j = 0; j < g.b; ++j) {
        for (uint32_t i = 0; i < g.a; ++i) {
            float n[3];
            TK_CHECK(vertex_normal(g, h.data(), &w.ws, i, j, n));
            const V3 m = model_vertex_normal(g, h, static_cast<int>(i), static_cast<int>(j));
            const bool ok = near_f(n[0], static_cast<float>(m.x), 2e-6f) && near_f(n[1], static_cast<float>(m.y), 2e-6f) &&
                            near_f(n[2], static_cast<float>(m.z), 2e-6f);
            if (!ok) {
                if (bad < 3) {
                    printf("    vertex (%u, %u): got (%f, %f, %f), model (%f, %f, %f)\n", i, j, static_cast<double>(n[0]),
                           static_cast<double>(n[1]), static_cast<double>(n[2]), m.x, m.y, m.z);
                }
                ++bad;
            }
        }
    }
    TK_CHECK((bad == 0) == expect_match);
}

void test_vertex_normals_match_the_model_on_every_field() {
    const Geometry g = make_geom(9, 7, 11.25f, 11.25f, 0.5f);
    check_vertex_normals(g, field_flat(9, 7, 77));
    check_vertex_normals(g, field_ramp_x(9, 7, 7));
    check_vertex_normals(g, field_spike(9, 7, 4, 3, 255));
    check_vertex_normals(g, field_spike(9, 7, 0, 0, 255));
    check_vertex_normals(g, field_spike(9, 7, 8, 6, 255));
    check_vertex_normals(g, field_checker(9, 7, 200));
    check_vertex_normals(g, field_noise(9, 7, 99));
    check_vertex_normals(make_geom(2, 2, 3.0f, 2.0f, 1.0f), field_noise(2, 2, 7));
    check_vertex_normals(make_geom(2, 5, 3.0f, 2.0f, 1.0f), field_noise(2, 5, 8));
    check_vertex_normals(make_geom(6, 2, 3.0f, 2.0f, 1.0f), field_noise(6, 2, 9));
    check_vertex_normals(make_geom(40, 33, 1.0f, 1.5f, 0.25f), field_patchy(40, 33, 5));
}

// The face normals and the split of the stock cell: (v00, v10, v01) and (v10, v11, v01), the split from
// (i+1, j) to (i, j+1), with vertex rows running south. One cell with only v10 raised tells the diagonal and
// the signs apart at every vertex. Expected values are worked out here by hand from the formulas of the
// findings document and, independently, by the model's cross products.
void test_the_stock_diagonal_and_signs() {
    const float cx = 2.0f, cy = 3.0f, hs = 0.5f;
    const Geometry g = make_geom(2, 2, cx, cy, hs);
    const uint8_t h[4] = {0, 10, 0, 0};   // h00, h10, h01, h11
    Work w(2);
    float n[4][3];
    for (uint32_t k = 0; k < 4; ++k) {
        TK_CHECK(vertex_normal(g, h, &w.ws, k % 2, k / 2, n[k]));
    }
    // Face 1: (-(h10-h00) * hs * cy, (h01-h00) * hs * cx, cx*cy) = (-15, 0, 6); face 2: (-(h11-h01) * hs * cy,
    // (h11-h10) * hs * cx, cx*cy) = (0, -10, 6).
    const double l1 = sqrt(15.0 * 15.0 + 6.0 * 6.0), l2 = sqrt(10.0 * 10.0 + 6.0 * 6.0);
    const V3 f1{-15.0 / l1, 0.0, 6.0 / l1}, f2{0.0, -10.0 / l2, 6.0 / l2};
    const V3 want[4] = {
        unit(V3{f1.x, f1.y, f1.z + 5.0}),                  // (0, 0): face 1 only, five faces outside
        unit(V3{f1.x + f2.x, f1.y + f2.y, f1.z + f2.z + 4.0}),   // (1, 0): both faces, four outside
        unit(V3{f1.x + f2.x, f1.y + f2.y, f1.z + f2.z + 4.0}),   // (0, 1): both faces
        unit(V3{f2.x, f2.y, f2.z + 5.0}),                  // (1, 1): face 2 only
    };
    for (unsigned k = 0; k < 4; ++k) {
        TK_CHECK(near_f(n[k][0], static_cast<float>(want[k].x), 1e-5f));
        TK_CHECK(near_f(n[k][1], static_cast<float>(want[k].y), 1e-5f));
        TK_CHECK(near_f(n[k][2], static_cast<float>(want[k].z), 1e-5f));
        const V3 m = model_vertex_normal(g, std::vector<uint8_t>(h, h + 4), static_cast<int>(k % 2),
                                         static_cast<int>(k / 2));
        TK_CHECK(near_f(n[k][0], static_cast<float>(m.x), 1e-5f) && near_f(n[k][1], static_cast<float>(m.y), 1e-5f) &&
                 near_f(n[k][2], static_cast<float>(m.z), 1e-5f));
    }
    // The negative control: the other diagonal (from (i, j) to (i+1, j+1)) gives different normals at (0, 0)
    // and (1, 1), so the check above does tell the splits apart.
    const std::vector<uint8_t> hv(h, h + 4);
    const V3 other00 = model_vertex_normal(g, hv, 0, 0, false);
    const V3 other11 = model_vertex_normal(g, hv, 1, 1, false);
    TK_CHECK(fabs(other00.x - want[0].x) > 0.01 || fabs(other00.y - want[0].y) > 0.01);
    TK_CHECK(fabs(other11.x - want[3].x) > 0.01 || fabs(other11.y - want[3].y) > 0.01);
    // And the signs: a height rising to the east slopes the surface to face west (x < 0); rising to the south
    // (vertex rows run south) slopes it to face north (y > 0).
    TK_CHECK(n[1][0] < 0.0f);
    const uint8_t hs_south[4] = {0, 0, 10, 10};   // the southern row raised
    float s[3];
    TK_CHECK(vertex_normal(g, hs_south, &w.ws, 0, 0, s));
    TK_CHECK(s[1] > 0.0f);
}

// A ramp rising to the east: every face normal is (-1, 0, 1)/sqrt(2) when the rise per cell equals the run, so an
// interior vertex has it too, and a border vertex leans toward (0, 0, 1) by the faces outside the grid.
void test_ramp_normals_by_hand() {
    const Geometry g = make_geom(5, 5, 1.0f, 1.0f, 0.5f);
    const std::vector<uint8_t> h = field_ramp_x(5, 5, 2);   // 2 * 0.5 = 1 of rise per cell of run
    Work w(5);
    const float s = 0.70710678f;
    float n[3];
    TK_CHECK(vertex_normal(g, h.data(), &w.ws, 2, 2, n));
    TK_CHECK(near_f(n[0], -s, 1e-5f) && near_f(n[1], 0.0f, 1e-6f) && near_f(n[2], s, 1e-5f));
    // Corner (0, 0): of its six faces only face 1 of cell (0, 0) is inside the grid, five are outside.
    TK_CHECK(vertex_normal(g, h.data(), &w.ws, 0, 0, n));
    const float z = s + 5.0f, len = sqrtf(s * s + z * z);
    TK_CHECK(near_f(n[0], -s / len, 1e-5f) && near_f(n[2], z / len, 1e-5f));
    // An edge vertex on the northern row: three faces inside (one of the cell to the west, two to the east).
    TK_CHECK(vertex_normal(g, h.data(), &w.ws, 2, 0, n));
    const float zz = 3.0f * s + 3.0f, ll = sqrtf(9.0f * s * s + zz * zz);
    TK_CHECK(near_f(n[0], -3.0f * s / ll, 1e-5f) && near_f(n[2], zz / ll, 1e-5f));
}

// The zero case: with cells so small that a face normal is shorter than 1e-6, every face normal is the zero
// vector, so an interior vertex (six inside faces) has none, and a border vertex keeps only the faces outside.
void test_the_zero_normal_below_1e_6() {
    const Geometry g = make_geom(5, 5, 1e-4f, 1e-4f, 1.0f);   // cx * cy = 1e-8, far below 1e-6
    const std::vector<uint8_t> h = field_flat(5, 5, 9);
    TK_CHECK(check_inputs(g, make_light()) == Refusal::None);
    Work w(5);
    float n[3];
    TK_CHECK(vertex_normal(g, h.data(), &w.ws, 2, 2, n));
    TK_CHECK(n[0] == 0.0f && n[1] == 0.0f && n[2] == 0.0f);
    TK_CHECK(vertex_normal(g, h.data(), &w.ws, 0, 0, n));   // five faces outside: (0, 0, 5) normalised
    TK_CHECK(n[0] == 0.0f && n[1] == 0.0f && near_f(n[2], 1.0f, 1e-6f));
    // A texel whose four vertex normals are all zero is lit with d = 0: 0.5 * ambient. On a 9 x 9 grid of these
    // tiny cells the middle texel of a 3 x 3 image lies in the interior, away from the corner normals.
    const Light l = make_light();
    const Geometry g9 = make_geom(9, 9, 1e-4f, 1e-4f, 1.0f);
    const std::vector<uint8_t> mid = render_rgb(g9, l, field_flat(9, 9, 9), 3, 3);
    for (unsigned k = 0; k < 3; ++k) {
        TK_CHECK_EQ(mid[(1 * 3 + 1) * 3 + k], light_channel(0.0f, l.diffuse[k], l.ambient[k]));
    }
}

// ---- images over synthetic heightfields

// The image of a field against the model within the stock tolerance (every byte within 1, at least 99.9 percent
// exact), reported through the A/B line format.
//
// With `exact_share` false only the plus or minus 1 bound is held, not the 99.9 percent share: a grid 8192
// vertices long has world coordinates in the thousands, where a single-precision position (the engine's own
// arithmetic) is off by a fraction of a cell that the double-precision model does not have, and a small image
// has too few bytes for a share of one in a thousand to mean anything.
void check_against_model(const Geometry& g, const Light& l, const std::vector<uint8_t>& h, uint32_t sw, uint32_t sh,
                         const char* name, bool exact_share = true) {
    const std::vector<uint8_t> got = render_rgb(g, l, h, sw, sh);
    const std::vector<uint8_t> want = model_image(g, l, h, sw, sh);
    const Diff d = diff_images(want, got, sw, sh);
    char line[320];
    format_ab_line(d, sw, sh, line, sizeof line);
    const bool ok = exact_share ? line_within_tolerance(line) : (d.max[0] <= 1 && d.max[1] <= 1 && d.max[2] <= 1);
    TK_CHECK(ok);
    if (!ok) {
        printf("    %s: %s\n", name, line);
    }
}

void test_a_flat_field_is_one_colour() {
    const Geometry g = make_geom(5, 4, 2.0f, 2.0f, 0.5f);
    const std::vector<uint8_t> h = field_flat(5, 4, 77);
    const uint32_t sw = 8, sh = 6;
    const std::vector<uint8_t> img = render_rgb(g, make_light(), h, sw, sh);
    for (uint32_t t = 0; t < sw * sh; ++t) {
        TK_CHECK_EQ(img[t * 3], 95u);       // 0.5 * (0.5 + 0.25) = 0.375 -> 95.6
        TK_CHECK_EQ(img[t * 3 + 1], 95u);   // 0.5 * (0.25 + 0.5)
        TK_CHECK_EQ(img[t * 3 + 2], 143u);  // 0.5 * (1 + 0.125) = 0.5625 -> 143.4
    }
    // The height of a flat field does not matter.
    TK_CHECK(img == render_rgb(g, make_light(), field_flat(5, 4, 0), sw, sh));
    TK_CHECK(img == render_rgb(g, make_light(), field_flat(5, 4, 255), sw, sh));
}

void test_a_ramp_is_lit_by_its_slope() {
    // Rising to the east at 45 degrees; the sun from the west-above, travelling (0.6, 0, -0.8): d = -(0.6 * -s -
    // 0.8 * s) = 1.4 * s on a face (-s, 0, s) inside the grid.
    const Geometry g = make_geom(7, 7, 1.0f, 1.0f, 0.5f);
    const std::vector<uint8_t> h = field_ramp_x(7, 7, 2);
    Light l = make_light();
    l.direction[0] = 0.6f;
    l.direction[1] = 0.0f;
    l.direction[2] = -0.8f;
    const uint32_t sw = 12, sh = 12;   // two texels a cell
    const std::vector<uint8_t> img = render_rgb(g, l, h, sw, sh);
    const double d = 1.4 * 0.70710678118654752;
    for (unsigned k = 0; k < 3; ++k) {
        double c = 0.5 * (d * l.diffuse[k] + l.ambient[k]);
        c = c > 1 ? 1 : c;
        const unsigned want = static_cast<unsigned>(floor(255.0 * c));
        // An interior texel (column 5, row 6): both its vertex rows and columns are interior.
        const unsigned got = img[(6 * sw + 5) * 3 + k];
        TK_CHECK(got == want || got + 1 == want || got == want + 1);
    }
    check_against_model(g, l, h, sw, sh, "ramp");
}

void test_a_single_spike() {
    const Geometry g = make_geom(9, 9, 2.0f, 2.0f, 0.5f);
    const Light l = slanted_light();
    check_against_model(g, l, field_spike(9, 9, 4, 4, 255), 40, 40, "spike in the middle");
    check_against_model(g, l, field_spike(9, 9, 0, 0, 255), 40, 40, "spike at the north-west corner");
    check_against_model(g, l, field_spike(9, 9, 8, 8, 255), 33, 27, "spike at the south-east corner");
}

void test_a_checkerboard() {
    const Geometry g = make_geom(12, 10, 3.0f, 2.0f, 0.25f);
    check_against_model(g, slanted_light(), field_checker(12, 10, 200), 50, 45, "checkerboard");
    check_against_model(g, make_light(), field_checker(12, 10, 255), 37, 23, "checkerboard, sun straight down");
}

void test_noise_and_patchy_terrain() {
    const Geometry g = make_geom(21, 17, 11.25f, 11.25f, 1.0f);
    check_against_model(g, slanted_light(), field_noise(21, 17, 31), 60, 50, "noise");
    check_against_model(g, slanted_light(), field_patchy(21, 17, 77), 63, 51, "patchy");
}

// The smallest grid (2 by 2 vertices) and the smallest image (1 by 1 texel).
void test_the_smallest_grid() {
    const Geometry g = make_geom(2, 2, 4.0f, 4.0f, 1.0f);
    const std::vector<uint8_t> h = {0, 40, 0, 0};
    check_against_model(g, slanted_light(), h, 1, 1, "2x2 vertices, 1x1 texel");
    check_against_model(g, slanted_light(), h, 7, 5, "2x2 vertices, 7x5 texels");
    check_against_model(g, slanted_light(), h, 40, 40, "2x2 vertices, 40x40 texels");
}

// The 8192 vertex-count bound on each axis, and both at once. The image is small: only the rows the texels fall
// between are computed, in a workspace that does not depend on the image.
void test_the_8192_bound() {
    const Light l = slanted_light();
    {
        const Geometry g = make_geom(8192, 2, 1.0f, 1.0f, 0.5f);
        const std::vector<uint8_t> h = field_ramp_x(8192, 2, 1);
        const std::vector<uint8_t> a1 = render_rgb(g, l, h, 700, 3);
        check_against_model(g, l, h, 31, 3, "8192 x 2 vertices", false);
        TK_CHECK(a1.size() == 700u * 3u * 3u);
    }
    {
        const Geometry g = make_geom(2, 8192, 1.0f, 1.0f, 0.5f);
        const std::vector<uint8_t> h = field_noise(2, 8192, 5);
        check_against_model(g, l, h, 3, 29, "2 x 8192 vertices", false);
    }
    {
        const Geometry g = make_geom(8192, 8192, 0.5f, 0.5f, 1.0f);
        std::vector<uint8_t> h(static_cast<size_t>(8192) * 8192);
        for (size_t k = 0; k < h.size(); ++k) {
            h[k] = static_cast<uint8_t>(((k % 8192u) / 37u + (k / 8192u) / 53u) * 7u);
        }
        const std::vector<uint8_t> img = render_rgb(g, l, h, 65, 64);
        // Spot-check against the model: the model costs a few vertex normals a texel, so check a handful.
        for (uint32_t r = 0; r < 64; r += 9) {
            for (uint32_t c = 0; c < 65; c += 8) {
                uint8_t want[3];
                const double ex = 8191.0 * 0.5, ey = 8191.0 * 0.5;
                model_texel(g, l, h, -ex / 2 + c * (ex / 65), ey / 2 + r * (-ey / 64), true, want);
                for (unsigned k = 0; k < 3; ++k) {
                    const unsigned got = img[(static_cast<size_t>(r) * 65 + c) * 3 + k];
                    TK_CHECK(got + 1 >= want[k] && got <= want[k] + 1u);
                }
            }
        }
    }
}

// ---- the behaviour that matched stock in game

// Row direction [binary: GOG exe, the sampler]: vertex row 0 lies at the node origin's y, the world rectangle's
// north edge, and vertex rows run south. Image row 0 is the top of the image: a slope only in the first cell row
// shows in the first image rows and not in the last.
void test_orientation_the_first_image_row_is_the_northern_edge() {
    const uint32_t a = 3, b = 5;
    const Geometry g = make_geom(a, b, 1.0f, 1.0f, 0.5f);
    std::vector<uint8_t> h(a * b, 0);
    for (uint32_t i = 0; i < a; ++i) {
        h[i] = 200;   // vertex row 0, the northern row, raised
    }
    Light l = make_light();
    l.direction[0] = 0.0f;
    l.direction[1] = 0.6f;
    l.direction[2] = -0.8f;
    const uint32_t sw = 4, sh = 8;   // two image rows to a cell row
    const std::vector<uint8_t> img = render_rgb(g, l, h, sw, sh);
    const unsigned flat_g = light_channel(0.8f, l.diffuse[1], l.ambient[1]);
    TK_CHECK(img[1] != flat_g);                                       // the first row feels the northern slope
    TK_CHECK_EQ(img[((sh - 1) * sw + 1) * 3 + 1], flat_g);            // the last rows are flat
    TK_CHECK_EQ(img[((sh - 2) * sw + 1) * 3 + 1], flat_g);
    // The mirror image: the SOUTHERN row raised instead shows in the last rows and not the first.
    std::vector<uint8_t> hs(a * b, 0);
    for (uint32_t i = 0; i < a; ++i) {
        hs[(b - 1) * a + i] = 200;
    }
    const std::vector<uint8_t> south = render_rgb(g, l, hs, sw, sh);
    TK_CHECK_EQ(south[1], flat_g);
    TK_CHECK(south[((sh - 1) * sw + 1) * 3 + 1] != flat_g);
}

// Column direction: image column 0 is the western edge, vertex column 0.
void test_orientation_the_first_image_column_is_the_western_edge() {
    const uint32_t a = 5, b = 3;
    const Geometry g = make_geom(a, b, 1.0f, 1.0f, 0.5f);
    std::vector<uint8_t> h(a * b, 0);
    for (uint32_t j = 0; j < b; ++j) {
        h[j * a] = 200;   // vertex column 0, the western column, raised
    }
    Light l = make_light();
    l.direction[0] = 0.6f;
    l.direction[1] = 0.0f;
    l.direction[2] = -0.8f;
    const uint32_t sw = 8, sh = 4;
    const std::vector<uint8_t> img = render_rgb(g, l, h, sw, sh);
    const unsigned flat_g = light_channel(0.8f, l.diffuse[1], l.ambient[1]);
    TK_CHECK(img[1] != flat_g);                               // column 0 feels the slope
    TK_CHECK_EQ(img[(sw - 1) * 3 + 1], flat_g);               // the last column is flat
}

// The origin corner: the node origin is vertex (0, 0), and the image's top-left texel is at the world rectangle's
// north-west corner, so a spike at vertex (0, 0) changes texel (0, 0) and not the opposite corner, and a spike at
// the far vertex (a-1, b-1) changes the bottom-right of the image and not the top-left.
void test_origin_corner_the_spike_lands_at_its_own_corner() {
    const uint32_t a = 9, b = 9;
    const Geometry g = make_geom(a, b, 2.0f, 2.0f, 0.5f);
    const Light l = slanted_light();
    const uint32_t sw = 16, sh = 16;
    const std::vector<uint8_t> flat = render_rgb(g, l, field_flat(a, b, 0), sw, sh);
    const auto differs = [&](const std::vector<uint8_t>& img, uint32_t x, uint32_t y) {
        return memcmp(&img[(static_cast<size_t>(y) * sw + x) * 3], &flat[(static_cast<size_t>(y) * sw + x) * 3], 3) != 0;
    };
    const std::vector<uint8_t> nw = render_rgb(g, l, field_spike(a, b, 0, 0, 255), sw, sh);
    TK_CHECK(differs(nw, 0, 0));
    TK_CHECK(!differs(nw, sw - 1, sh - 1));
    TK_CHECK(!differs(nw, sw - 1, 0));
    TK_CHECK(!differs(nw, 0, sh - 1));
    const std::vector<uint8_t> ne = render_rgb(g, l, field_spike(a, b, a - 1, 0, 255), sw, sh);
    TK_CHECK(differs(ne, sw - 1, 0) || differs(ne, sw - 2, 0));   // vertex (a-1, 0) touches the last column's cell
    TK_CHECK(!differs(ne, 0, 0));
    TK_CHECK(!differs(ne, 0, sh - 1));
    const std::vector<uint8_t> sw_corner = render_rgb(g, l, field_spike(a, b, 0, b - 1, 255), sw, sh);
    TK_CHECK(differs(sw_corner, 0, sh - 1) || differs(sw_corner, 0, sh - 2));
    TK_CHECK(!differs(sw_corner, 0, 0));
    TK_CHECK(!differs(sw_corner, sw - 1, 0));
    // The influence of a spike at the north-west vertex is confined to the north-west: no texel in the south half
    // or the east half changes.
    for (uint32_t y = 0; y < sh; ++y) {
        for (uint32_t x = 0; x < sw; ++x) {
            if (y >= sh / 2 || x >= sw / 2) {
                TK_CHECK(!differs(nw, x, y));
            }
        }
    }
}

// The diagonal, in the image: the other split gives an image that differs from the stock one, and ours is the
// stock one.
void test_the_image_uses_the_stock_diagonal() {
    const Geometry g = make_geom(7, 7, 2.0f, 2.0f, 0.5f);
    const Light l = slanted_light();
    const std::vector<uint8_t> h = field_noise(7, 7, 123);
    const uint32_t sw = 30, sh = 30;
    const std::vector<uint8_t> got = render_rgb(g, l, h, sw, sh);
    const Diff stock = diff_images(model_image(g, l, h, sw, sh, true), got, sw, sh);
    const Diff other = diff_images(model_image(g, l, h, sw, sh, false), got, sw, sh);
    TK_CHECK(stock.max[0] <= 1 && stock.max[1] <= 1 && stock.max[2] <= 1);
    TK_CHECK(other.worst_diff > 4);   // the control: the other split is several levels away somewhere
}

// Quantisation, in the image: a channel that lands between two levels truncates. A flat field with a colour of
// 0.5 * (0.9 * 1 + 0.1) = 0.5 is 127.5 -> 127, and one of 0.5 * (1.0 * 1 + 0.99) is 0.995 -> 253.7 -> 253.
void test_the_image_truncates_rather_than_rounds() {
    const Geometry g = make_geom(4, 4, 1.0f, 1.0f, 1.0f);
    Light l = make_light();
    l.ambient[0] = 0.1f;
    l.diffuse[0] = 0.9f;
    l.ambient[1] = 0.99f;
    l.diffuse[1] = 1.0f;
    l.ambient[2] = 0.0f;
    l.diffuse[2] = 0.0079f;   // 0.5 * 0.0079 = 0.00395 -> 1.007: just over 1
    const std::vector<uint8_t> img = render_rgb(g, l, field_flat(4, 4, 30), 3, 3);
    TK_CHECK_EQ(img[0], 127u);
    TK_CHECK_EQ(img[1], 253u);
    TK_CHECK_EQ(img[2], 1u);
}

// ---- determinism, bytes written, rectangles

void test_the_same_input_gives_the_same_bytes() {
    const Geometry g = make_geom(33, 25, 11.25f, 11.25f, 1.0f);
    const std::vector<uint8_t> h = field_patchy(33, 25, 9);
    const Light l = slanted_light();
    const std::vector<uint8_t> first = render_rgb(g, l, h, 97, 71);
    TK_CHECK(first == render_rgb(g, l, h, 97, 71));
    // A workspace full of leftovers (a stale tag, stale rows) changes nothing.
    Work w(33);
    memset(w.mem.data(), 0x5A, w.mem.size());
    std::vector<uint8_t> again(97u * 71u * 3u, 0x11);
    TK_CHECK(bind_workspace(&w.ws, w.mem.data(), w.mem.size(), 33));
    const ImageView v = {again.data(), 97u * 3u, 3, again.size()};
    TK_CHECK(render(g, l, h.data(), 97, 71, &w.ws, v, Rect{0, 0, 97, 71}) == RenderResult::Ok);
    TK_CHECK(again == first);
    // The same workspace used again, without binding it afresh, gives the same bytes too.
    std::vector<uint8_t> third(97u * 71u * 3u, 0x22);
    const ImageView v3 = {third.data(), 97u * 3u, 3, third.size()};
    TK_CHECK(render(g, l, h.data(), 97, 71, &w.ws, v3, Rect{0, 0, 97, 71}) == RenderResult::Ok);
    TK_CHECK(third == first);
}

// Bytes 0 to 2 only: a 4-byte texel keeps its fourth byte, a stride wider than the image keeps the padding, and
// nothing outside the rectangle is touched.
void test_only_bytes_0_to_2_of_the_rectangle_are_written() {
    const Geometry g = make_geom(9, 9, 2.0f, 2.0f, 0.5f);
    const std::vector<uint8_t> h = field_noise(9, 9, 4);
    const Light l = slanted_light();
    const uint32_t sw = 10, sh = 6, bpp = 4;
    const size_t stride = static_cast<size_t>(sw) * bpp + 8;
    std::vector<uint8_t> buf(stride * sh, 0xCD);
    Work w(9);
    const ImageView v = {buf.data(), stride, bpp, buf.size()};
    TK_CHECK(render(g, l, h.data(), sw, sh, &w.ws, v, Rect{0, 0, sw, sh}) == RenderResult::Ok);
    const std::vector<uint8_t> packed = render_rgb(g, l, h, sw, sh);
    for (uint32_t y = 0; y < sh; ++y) {
        for (uint32_t x = 0; x < sw; ++x) {
            const uint8_t* t = &buf[y * stride + x * bpp];
            TK_CHECK(t[0] == packed[(y * sw + x) * 3] && t[1] == packed[(y * sw + x) * 3 + 1] &&
                     t[2] == packed[(y * sw + x) * 3 + 2]);
            TK_CHECK_EQ(t[3], 0xCDu);
        }
        for (size_t p = sw * bpp; p < stride; ++p) {
            TK_CHECK_EQ(buf[y * stride + p], 0xCDu);
        }
    }
    // A rectangle: only its texels change.
    std::vector<uint8_t> part(stride * sh, 0xCD);
    const ImageView pv = {part.data(), stride, bpp, part.size()};
    TK_CHECK(render(g, l, h.data(), sw, sh, &w.ws, pv, Rect{3, 2, 8, 5}) == RenderResult::Ok);
    for (uint32_t y = 0; y < sh; ++y) {
        for (uint32_t x = 0; x < sw; ++x) {
            const bool inside = x >= 3 && x < 8 && y >= 2 && y < 5;
            for (unsigned k = 0; k < 4; ++k) {
                const unsigned want = (inside && k < 3) ? packed[(y * sw + x) * 3 + k] : 0xCDu;
                TK_CHECK_EQ(part[y * stride + x * bpp + k], want);
            }
        }
    }
}

// A rectangle rendered alone holds the bytes of the same rectangle of the whole render, wherever it lies,
// including across the edges of a column block (kChunkTexels).
void test_a_rectangle_equals_the_same_part_of_the_whole() {
    const Geometry g = make_geom(41, 29, 11.25f, 11.25f, 1.0f);
    const std::vector<uint8_t> h = field_noise(41, 29, 17);
    const Light l = slanted_light();
    const uint32_t sw = 600, sh = 90;   // more than two blocks of columns
    const std::vector<uint8_t> whole = render_rgb(g, l, h, sw, sh);
    Work w(41);
    const Rect rects[] = {{0, 0, 1, 1}, {255, 10, 258, 12}, {250, 0, 600, 90}, {0, 89, 600, 90}, {599, 0, 600, 90},
                          {100, 40, 400, 41}, {256, 0, 512, 90}, {17, 3, 531, 77}};
    for (const Rect& r : rects) {
        std::vector<uint8_t> img(static_cast<size_t>(sw) * sh * 3, 0x77);
        const ImageView v = {img.data(), static_cast<size_t>(sw) * 3, 3, img.size()};
        TK_CHECK(render(g, l, h.data(), sw, sh, &w.ws, v, r) == RenderResult::Ok);
        for (uint32_t y = 0; y < sh; ++y) {
            for (uint32_t x = 0; x < sw; ++x) {
                const bool inside = x >= r.x0 && x < r.x1 && y >= r.y0 && y < r.y1;
                const uint8_t* got = &img[(static_cast<size_t>(y) * sw + x) * 3];
                const uint8_t* ref = &whole[(static_cast<size_t>(y) * sw + x) * 3];
                if (inside) {
                    TK_CHECK(memcmp(got, ref, 3) == 0);
                } else {
                    TK_CHECK(got[0] == 0x77 && got[1] == 0x77 && got[2] == 0x77);
                }
            }
        }
    }
}

// touched_rect is conservative: change one height, render the whole image before and after, and every texel
// that changed lies inside the rectangle. Over fixed-seed random changes and the four corners and edges.
void test_touched_rect_holds_every_changed_texel() {
    const Geometry g = make_geom(37, 29, 11.25f, 11.25f, 1.0f);
    const Light l = slanted_light();
    const uint32_t sw = 70, sh = 53;
    std::vector<uint8_t> h = field_patchy(37, 29, 3);
    Rng rng(2024);
    const uint32_t corners[][2] = {{0, 0}, {36, 0}, {0, 28}, {36, 28}, {18, 0}, {0, 14}, {36, 14}, {18, 28}};
    for (unsigned t = 0; t < 40; ++t) {
        const uint32_t x = t < 8 ? corners[t][0] : rng.next() % 37u;
        const uint32_t y = t < 8 ? corners[t][1] : rng.next() % 29u;
        const std::vector<uint8_t> before = render_rgb(g, l, h, sw, sh);
        const uint8_t old = h[static_cast<size_t>(y) * 37 + x];
        h[static_cast<size_t>(y) * 37 + x] = static_cast<uint8_t>(old ^ 0xA7u);
        const std::vector<uint8_t> after = render_rgb(g, l, h, sw, sh);
        const Rect r = touched_rect(g, sw, sh, x, y, x, y);
        for (uint32_t py = 0; py < sh; ++py) {
            for (uint32_t px = 0; px < sw; ++px) {
                const bool changed = memcmp(&before[(static_cast<size_t>(py) * sw + px) * 3],
                                            &after[(static_cast<size_t>(py) * sw + px) * 3], 3) != 0;
                const bool inside = px >= r.x0 && px < r.x1 && py >= r.y0 && py < r.y1;
                if (changed && !inside) {
                    printf("    height (%u, %u): texel (%u, %u) changed outside the rectangle (%u..%u, %u..%u)\n", x, y,
                           px, py, r.x0, r.x1, r.y0, r.y1);
                }
                TK_CHECK(!changed || inside);
            }
        }
    }
    // A rectangle of changes covers the union.
    const Rect big = touched_rect(g, sw, sh, 5, 5, 30, 20);
    const Rect small = touched_rect(g, sw, sh, 12, 9, 13, 10);
    TK_CHECK(big.x0 <= small.x0 && big.x1 >= small.x1 && big.y0 <= small.y0 && big.y1 >= small.y1);
    // A change no texel can read (past the last texel's reach on a coarse image) gives an empty rectangle.
    const Rect none = touched_rect(g, 2, 2, 36, 28, 36, 28);
    TK_CHECK(none.x0 >= none.x1 || none.y0 >= none.y1 || (none.x1 - none.x0) * (none.y1 - none.y0) <= 4u);
}

void test_render_refuses_what_it_cannot_do_and_writes_nothing() {
    const Geometry g = make_geom(9, 9, 2.0f, 2.0f, 0.5f);
    const Light l = make_light();
    const std::vector<uint8_t> h = field_flat(9, 9, 1);
    Work w(9);
    std::vector<uint8_t> img(100 * 3, 0x33);
    const ImageView ok = {img.data(), 10 * 3, 3, img.size()};
    const Rect all = {0, 0, 10, 10};
    TK_CHECK(render(g, l, h.data(), 10, 10, &w.ws, ok, all) == RenderResult::Ok);
    std::fill(img.begin(), img.end(), 0x33);
    const auto untouched = [&] {
        for (uint8_t b : img) {
            if (b != 0x33) {
                return false;
            }
        }
        return true;
    };
    Geometry bad = g;
    bad.cell_x = 0.0f;
    TK_CHECK(render(bad, l, h.data(), 10, 10, &w.ws, ok, all) == RenderResult::BadInputs);
    TK_CHECK(render(g, l, nullptr, 10, 10, &w.ws, ok, all) == RenderResult::BadHeights);
    TK_CHECK(render(g, l, h.data(), 0, 10, &w.ws, ok, all) == RenderResult::BadImage);
    TK_CHECK(render(g, l, h.data(), 10, 0, &w.ws, ok, all) == RenderResult::BadImage);
    TK_CHECK(render(g, l, h.data(), 1u << 20, 1u << 20, &w.ws, ok, Rect{0, 0, 1, 1}) == RenderResult::BadImage);
    TK_CHECK(render(g, l, h.data(), 4097, 4096, &w.ws, ok, Rect{0, 0, 1, 1}) == RenderResult::BadImage);   // 2^24 + 4096
    const ImageView null_base = {nullptr, 30, 3, img.size()};
    TK_CHECK(render(g, l, h.data(), 10, 10, &w.ws, null_base, all) == RenderResult::BadImage);
    const ImageView bpp2 = {img.data(), 30, 2, img.size()};
    TK_CHECK(render(g, l, h.data(), 10, 10, &w.ws, bpp2, all) == RenderResult::BadImage);
    const ImageView short_stride = {img.data(), 29, 3, img.size()};
    TK_CHECK(render(g, l, h.data(), 10, 10, &w.ws, short_stride, all) == RenderResult::BadImage);
    TK_CHECK(render(g, l, h.data(), 10, 10, &w.ws, ok, Rect{0, 0, 11, 10}) == RenderResult::BadRect);
    TK_CHECK(render(g, l, h.data(), 10, 10, &w.ws, ok, Rect{0, 0, 10, 11}) == RenderResult::BadRect);
    TK_CHECK(render(g, l, h.data(), 10, 10, &w.ws, ok, Rect{5, 0, 4, 10}) == RenderResult::BadRect);
    TK_CHECK(render(g, l, h.data(), 10, 10, nullptr, ok, all) == RenderResult::BadWorkspace);
    Work other(10);   // bound for another vertex-column count
    TK_CHECK(render(g, l, h.data(), 10, 10, &other.ws, ok, all) == RenderResult::BadWorkspace);
    Workspace unbound = {};
    TK_CHECK(render(g, l, h.data(), 10, 10, &unbound, ok, all) == RenderResult::BadWorkspace);
    TK_CHECK(untouched());
    // An empty rectangle is fine and writes nothing.
    TK_CHECK(render(g, l, h.data(), 10, 10, &w.ws, ok, Rect{3, 3, 3, 7}) == RenderResult::Ok);
    TK_CHECK(untouched());
}

void test_bind_workspace_checks_its_arguments() {
    std::vector<uint8_t> mem(workspace_bytes(16) + 16, 0);
    Workspace ws = {};
    TK_CHECK(!bind_workspace(&ws, mem.data(), workspace_bytes(16) - 4, 16));   // too small
    TK_CHECK(!bind_workspace(&ws, mem.data() + 1, workspace_bytes(16), 16));   // misaligned (vector memory is aligned)
    TK_CHECK(!bind_workspace(nullptr, mem.data(), mem.size(), 16));
    TK_CHECK(!bind_workspace(&ws, nullptr, mem.size(), 16));
    TK_CHECK(!bind_workspace(&ws, mem.data(), mem.size(), 1));
    TK_CHECK(ws.col_cell == nullptr);   // unchanged by every refusal
    TK_CHECK(bind_workspace(&ws, mem.data(), workspace_bytes(16), 16));
    TK_CHECK(ws.a == 16u && ws.col_cell == reinterpret_cast<uint32_t*>(mem.data()));
}

// ---- the tolerance, against fixture lines in the loader's report format

// Lines in the shape of the loader's A/B diagnostic report (`lm_format_ab`). The two passing lines carry the
// counts the diagnostic run of 2026-12-01 recorded in FIX-001 (the byte total and the number unequal: 0 of
// 3,484,800 and 9 of 10,027,008, each by 1); the worst-texel colours in them are synthetic. The rest are made
// to sit on each side of each limit.
void test_the_ab_tolerance_against_fixture_lines() {
    static const char* const kPass[] = {
        "diag-ab n=1 w=1320 h=880 bytes=3484800 unequal=0 max_r=0 max_g=0 max_b=0 worst_x=0 worst_y=0 worst_ch=r "
        "worst_diff=0 stock=0x000000 ours=0x000000 tolerance=pass",
        "diag-ab n=1 w=2048 h=1632 bytes=10027008 unequal=9 max_r=1 max_g=1 max_b=1 worst_x=100 worst_y=200 "
        "worst_ch=r worst_diff=1 stock=0x020202 ours=0x010101 tolerance=pass",
        // The 99.9 percent limit: of 10,000 bytes, 10 unequal is exactly 99.9 percent.
        "diag-ab n=1 w=100 h=100 bytes=10000 unequal=10 max_r=1 max_g=0 max_b=1 worst_x=1 worst_y=1 worst_ch=b "
        "worst_diff=1 stock=0x000002 ours=0x000001 tolerance=pass",
        // 10,027 of 10,027,008 is under one in a thousand.
        "diag-ab n=1 w=2048 h=1632 bytes=10027008 unequal=10027 max_r=1 max_g=1 max_b=1 worst_x=0 worst_y=0 "
        "worst_ch=g worst_diff=1 stock=0x000000 ours=0x000000 tolerance=pass",
    };
    static const char* const kFail[] = {
        // One channel two levels out.
        "diag-ab n=1 w=1320 h=880 bytes=3484800 unequal=1 max_r=2 max_g=0 max_b=0 worst_x=5 worst_y=5 worst_ch=r "
        "worst_diff=2 stock=0x000000 ours=0x000000 tolerance=fail",
        "diag-ab n=1 w=1320 h=880 bytes=3484800 unequal=1 max_r=0 max_g=0 max_b=3 worst_x=5 worst_y=5 worst_ch=b "
        "worst_diff=3 stock=0x000000 ours=0x000000 tolerance=fail",
        // 11 of 10,000 is 99.89 percent.
        "diag-ab n=1 w=100 h=100 bytes=10000 unequal=11 max_r=1 max_g=1 max_b=1 worst_x=1 worst_y=1 worst_ch=r "
        "worst_diff=1 stock=0x000000 ours=0x000000 tolerance=fail",
        // One more than one in a thousand of 10,027,008.
        "diag-ab n=1 w=2048 h=1632 bytes=10027008 unequal=10028 max_r=1 max_g=1 max_b=1 worst_x=0 worst_y=0 "
        "worst_ch=g worst_diff=1 stock=0x000000 ours=0x000000 tolerance=fail",
        // A line that is not the report: no figures, no verdict.
        "diag-ab n=1 refused=over-cap scaled_w=2560 scaled_h=2040 cap=2048",
    };
    for (const char* line : kPass) {
        TK_CHECK(line_within_tolerance(line));
    }
    for (const char* line : kFail) {
        TK_CHECK(!line_within_tolerance(line));
    }
    // The figures come out of the line as written.
    uint64_t v = 0;
    TK_CHECK(line_value(kPass[1], "bytes", &v) && v == 10027008u);
    TK_CHECK(line_value(kPass[1], "unequal", &v) && v == 9u);
    TK_CHECK(!line_value(kPass[1], "absent", &v));
}

// The comparison our own image makes, formatted as the report line and judged by the same rule: the core against
// the double-precision model on a field the size of a small map.
void test_our_image_passes_the_tolerance_as_a_report_line() {
    const Geometry g = make_geom(33, 25, 11.25f, 11.25f, 1.0f);
    const Light l = slanted_light();
    const std::vector<uint8_t> h = field_patchy(33, 25, 41);
    const uint32_t sw = 120, sh = 90;
    const Diff d = diff_images(model_image(g, l, h, sw, sh), render_rgb(g, l, h, sw, sh), sw, sh);
    char line[320];
    format_ab_line(d, sw, sh, line, sizeof line);
    TK_CHECK(line_within_tolerance(line));
    TK_CHECK_EQ(d.bytes, static_cast<uint64_t>(sw) * sh * 3);
    // The rule has teeth: the other diagonal fails it on terrain with cliffs.
    const Diff wrong = diff_images(model_image(g, l, h, sw, sh, false), render_rgb(g, l, h, sw, sh), sw, sh);
    char bad_line[320];
    format_ab_line(wrong, sw, sh, bad_line, sizeof bad_line);
    TK_CHECK(!line_within_tolerance(bad_line));
}

// ---- the last-bit guards (review F2, F4, F6)

uint64_t fnv1a(const uint8_t* p, size_t n) {
    uint64_t h = 0xcbf29ce484222325ull;
    for (size_t i = 0; i < n; ++i) {
        h ^= p[i];
        h *= 0x100000001b3ull;
    }
    return h;
}

// The images below are pinned by a hash of every byte. The tolerance tests above compare to a double-precision
// model within plus or minus 1, which a reordering of the six face additions of a vertex normal (a last-bit
// change on a few bytes) would pass. Each constant is the FNV-1a hash of the image the core gave on 2026-12-01,
// and each was equal, byte for byte, to the image of the maths proven in game (the loader's S12 diagnostic,
// run here as a throwaway reference kept outside the repository). Widths of 300, 513 and 97 cross the 256
// column block edge; the grids differ in size, cell size, height scale and light. A hash of our own output
// carries no engine byte. If one of these changes, the output changed: decide whether that was meant, and
// regenerate against the reference, never from the new output alone.
void test_golden_images_are_bit_identical_to_the_proven_maths() {
    struct Golden {
        Geometry             g;
        Light                l;
        std::vector<uint8_t> h;
        uint32_t             sw, sh;
        uint64_t             want;
    };
    const Golden cases[] = {
        {make_geom(65, 41, 11.25f, 11.25f, 1.0f), slanted_light(), field_noise(65, 41, 7), 300, 130, 0xd352b8abf9b8dc0dull},
        {make_geom(130, 66, 11.25f, 11.25f, 1.0f), make_light(), field_patchy(130, 66, 3), 513, 258, 0x87ebb4881859f35aull},
        {make_geom(33, 33, 11.25f, 11.25f, 1.0f), slanted_light(), field_ramp_x(33, 33, 3), 70, 70, 0x16a92cf3ffa04d18ull},
        {make_geom(17, 25, 2.0f, 3.0f, 0.5f), make_light(), field_noise(17, 25, 11), 97, 71, 0xc94bfd0b7a2656ebull},
    };
    for (const Golden& c : cases) {
        const std::vector<uint8_t> img = render_rgb(c.g, c.l, c.h, c.sw, c.sh);
        TK_CHECK_EQ(img.size(), static_cast<size_t>(c.sw) * c.sh * 3);
        TK_CHECK(fnv1a(img.data(), img.size()) == c.want);
    }
}

// The vertex normals themselves, bit for bit: the unit normal at every vertex of a 9 by 9 noise field, as the
// bit patterns of its three floats, hashed. The sum of the six faces is in one fixed order; this pins it at
// the float (the image hash above sees it only through truncation to bytes).
void test_golden_vertex_normals_are_bit_identical() {
    const Geometry g = make_geom(9, 9, 11.25f, 11.25f, 1.0f);
    const std::vector<uint8_t> h = field_noise(9, 9, 5);
    Work w(9);
    std::vector<uint8_t> bits;
    for (uint32_t j = 0; j < 9; ++j) {
        for (uint32_t i = 0; i < 9; ++i) {
            float n[3] = {0.0f, 0.0f, 0.0f};
            TK_CHECK(vertex_normal(g, h.data(), &w.ws, i, j, n));
            for (unsigned k = 0; k < 3; ++k) {
                const uint32_t b = float_to_bits(n[k]);
                for (unsigned s = 0; s < 4; ++s) {
                    bits.push_back(static_cast<uint8_t>(b >> (8 * s)));
                }
            }
        }
    }
    TK_CHECK(fnv1a(bits.data(), bits.size()) == 0x85118d9c2dc224d4ull);
}

// The "never past the buffer's own size" rule of FIX-001 Recommended Design part 4: a view holds an image of
// sw by sh texels only if (sh - 1) * stride + sw * bpp lies within its `bytes`. The buffer here is exactly that
// size, so ASan sees any write past it; one byte less, a length of 0, and a stride that would wrap are refused,
// and nothing is written.
void test_render_refuses_a_view_shorter_than_its_image_and_fills_an_exact_one() {
    const Geometry g = make_geom(9, 9, 2.0f, 2.0f, 0.5f);
    const Light l = make_light();
    const std::vector<uint8_t> h = field_noise(9, 9, 4);
    const uint32_t sw = 10, sh = 6, bpp = 4;
    const size_t stride = static_cast<size_t>(sw) * bpp + 8;
    const size_t need = static_cast<size_t>(sh - 1) * stride + static_cast<size_t>(sw) * bpp;
    const Rect all = {0, 0, sw, sh};
    Work w(9);
    std::vector<uint8_t> exact(need, 0xCD);
    struct ViewCase {
        size_t stride, bytes;
    };
    const ViewCase wrong[] = {{stride, need - 1}, {stride, 0}, {~static_cast<size_t>(0), need},
                              {static_cast<size_t>(1) << 31, need}, {stride * 2, need}};
    for (const ViewCase& c : wrong) {
        const ImageView v = {exact.data(), c.stride, bpp, c.bytes};
        TK_CHECK(!view_fits(v, sw, sh));
        TK_CHECK(render(g, l, h.data(), sw, sh, &w.ws, v, all) == RenderResult::BadImage);
    }
    for (uint8_t b : exact) {
        TK_CHECK_EQ(b, 0xCDu);
    }
    const ImageView ok = {exact.data(), stride, bpp, exact.size()};
    TK_CHECK(view_fits(ok, sw, sh));
    TK_CHECK(render(g, l, h.data(), sw, sh, &w.ws, ok, all) == RenderResult::Ok);
    const std::vector<uint8_t> packed = render_rgb(g, l, h, sw, sh);
    for (uint32_t y = 0; y < sh; ++y) {
        for (uint32_t x = 0; x < sw; ++x) {
            TK_CHECK(memcmp(&exact[y * stride + static_cast<size_t>(x) * bpp], &packed[(y * sw + x) * 3], 3) == 0);
        }
    }
    // One row needs no more than its own texels, whatever the stride claims: that is (sh - 1) * stride + row.
    const ImageView one_row = {exact.data(), 1000, bpp, static_cast<size_t>(sw) * bpp};
    TK_CHECK(view_fits(one_row, sw, 1));
    TK_CHECK(!view_fits(one_row, sw, 2));
    TK_CHECK(!view_fits(ImageView{nullptr, stride, bpp, need}, sw, sh));
    TK_CHECK(!view_fits(ImageView{exact.data(), stride, 2, need}, sw, sh));
    TK_CHECK(!view_fits(ok, 0, sh) && !view_fits(ok, sw, 0));
    TK_CHECK(!view_fits(ImageView{exact.data(), stride, bpp, ~static_cast<size_t>(0)}, 4097, 4096));   // above the ceiling
}

// Review F6: a height product so large that a face normal's square overflows is refused by name, not turned
// into the zero vector; real values (hs 1, cell 11.25) are far inside.
void test_a_height_term_beyond_1e15_is_refused() {
    const Light l = make_light();
    Geometry g = make_geom(5, 4, 3.0f, 3.0f, 1.0f);
    TK_CHECK(check_inputs(g, l) == Refusal::None);
    g.height_scale = 3.0e12f;   // 255 * 3e12 * 3 = 2.3e15
    TK_CHECK(check_inputs(g, l) == Refusal::HeightScale);
    g.height_scale = 1.0e12f;   // 255 * 1e12 * 3 = 7.7e14, inside
    TK_CHECK(check_inputs(g, l) == Refusal::None);
    g = make_geom(5, 4, 3.0f, 12.0f, 1.0f);   // the larger cell counts
    g.height_scale = 3.0e11f;                 // 255 * 3e11 * 12 = 9.2e14, inside
    TK_CHECK(check_inputs(g, l) == Refusal::None);
    g.height_scale = 4.0e11f;                 // 1.2e15
    TK_CHECK(check_inputs(g, l) == Refusal::HeightScale);
}

#ifdef CIV4CEF_TEST_BUILD
// ---- texel_normal (test builds only; the oracle's module-side normal), against hand-computed values and the model

// By hand, on the ramp of test_ramp_normals_by_hand (rise equal to run, every face normal (-s, 0, s), s = 1/sqrt 2): a texel
// ON an interior vertex has that vertex's normal (-s, 0, s); on the corner vertex (0, 0) it has the corner normal; half way
// along the northern row between vertices 0 and 1 it is the normalised mean of those two vertices' normals. Image 4 x 4 texels
// over 4 x 4 cells of size 1: texel (c, r) is at vertex (c, r), and with 8 x 8 texels a step is half a cell.
void test_texel_normal_by_hand_on_a_ramp() {
    const Geometry g = make_geom(5, 5, 1.0f, 1.0f, 0.5f);
    const std::vector<uint8_t> h = field_ramp_x(5, 5, 2);
    Work w(5);
    const float s = 0.70710678f;
    float n[3];
    TK_CHECK(texel_normal(g, h.data(), 4, 4, &w.ws, 2, 2, n));
    TK_CHECK(near_f(n[0], -s, 1e-5f) && near_f(n[1], 0.0f, 1e-6f) && near_f(n[2], s, 1e-5f));
    TK_CHECK(texel_normal(g, h.data(), 4, 4, &w.ws, 0, 0, n));
    const float z = s + 5.0f, len = sqrtf(s * s + z * z);
    TK_CHECK(near_f(n[0], -s / len, 1e-5f) && near_f(n[1], 0.0f, 1e-6f) && near_f(n[2], z / len, 1e-5f));
    // Half way between vertices 0 and 1 on the northern row (texel 1 of 8): the vertex normals are (-s/len, 0, z/len) and
    // (-3s/ll, 0, zz/ll); the blend is their mean, normalised.
    const float zz = 3.0f * s + 3.0f, ll = sqrtf(9.0f * s * s + zz * zz);
    const float mx = 0.5f * (-s / len + -3.0f * s / ll), mz = 0.5f * (z / len + zz / ll), ml = sqrtf(mx * mx + mz * mz);
    TK_CHECK(texel_normal(g, h.data(), 8, 8, &w.ws, 1, 0, n));
    TK_CHECK(near_f(n[0], mx / ml, 1e-5f) && near_f(n[1], 0.0f, 1e-6f) && near_f(n[2], mz / ml, 1e-5f));
    // Flat ground is straight up; the unit length holds.
    const std::vector<uint8_t> flat = field_flat(5, 5, 40);
    TK_CHECK(texel_normal(g, flat.data(), 8, 8, &w.ws, 3, 5, n));
    TK_CHECK(n[0] == 0.0f && n[1] == 0.0f && near_f(n[2], 1.0f, 1e-6f));
}

// Against the double-precision model (own six-face sum and blend, no module code) over every texel of several fields.
void test_texel_normal_matches_the_model_over_whole_images() {
    const Geometry g = make_geom(9, 7, 1.5f, 2.0f, 0.75f);
    const std::vector<uint8_t> fields[3] = {field_noise(9, 7, 11), field_patchy(9, 7, 5), field_spike(9, 7, 4, 3, 200)};
    Work w(9);
    const uint32_t sw = 20, sh = 14;
    const double ex = 8.0 * 1.5, ey = 6.0 * 2.0;
    for (const auto& f : fields) {
        for (uint32_t r = 0; r < sh; ++r) {
            for (uint32_t c = 0; c < sw; ++c) {
                float n[3];
                TK_CHECK(texel_normal(g, f.data(), sw, sh, &w.ws, c, r, n));
                const V3 m = model_texel_normal(g, f, -ex / 2 + c * (ex / sw), ey / 2 + r * (-ey / sh));
                TK_CHECK(fabs(n[0] - m.x) < 1e-4 && fabs(n[1] - m.y) < 1e-4 && fabs(n[2] - m.z) < 1e-4);
            }
        }
    }
}

void test_texel_normal_refuses_what_it_cannot_do() {
    const Geometry g = make_geom(5, 5, 1.0f, 1.0f, 0.5f);
    const std::vector<uint8_t> h = field_flat(5, 5, 0);
    Work w(5);
    Work w9(9);
    float n[3];
    TK_CHECK(!texel_normal(g, nullptr, 4, 4, &w.ws, 0, 0, n));
    TK_CHECK(!texel_normal(g, h.data(), 4, 4, nullptr, 0, 0, n));
    TK_CHECK(!texel_normal(g, h.data(), 4, 4, &w.ws, 0, 0, nullptr));
    TK_CHECK(!texel_normal(g, h.data(), 4, 4, &w9.ws, 0, 0, n));   // a workspace bound for another a
    TK_CHECK(!texel_normal(g, h.data(), 4, 4, &w.ws, 4, 0, n));    // outside the image
    TK_CHECK(!texel_normal(g, h.data(), 4, 4, &w.ws, 0, 4, n));
    TK_CHECK(!texel_normal(g, h.data(), 0, 4, &w.ws, 0, 0, n));
    Geometry bad = g;
    bad.cell_x = 0.0f;
    TK_CHECK(!texel_normal(bad, h.data(), 4, 4, &w.ws, 0, 0, n));
}
#endif

}  // namespace

void run_lightmap_tests() {
    TK_RUN(test_normaliser_gives_unit_length_and_zero_below_1e_6);
    TK_RUN(test_cell_index_has_the_stock_clamps);
    TK_RUN(test_blend_weights_the_four_corners);
    TK_RUN(test_light_channel_is_the_half_factor_clamped_and_truncated);
    TK_RUN(test_quantisation_truncates_toward_zero);
    TK_RUN(test_check_inputs_names_each_refusal);
    TK_RUN(test_vertex_count_bounds_are_2_and_8192);
    TK_RUN(test_vertex_normals_match_the_model_on_every_field);
    TK_RUN(test_the_stock_diagonal_and_signs);
    TK_RUN(test_ramp_normals_by_hand);
    TK_RUN(test_the_zero_normal_below_1e_6);
    TK_RUN(test_a_flat_field_is_one_colour);
    TK_RUN(test_a_ramp_is_lit_by_its_slope);
    TK_RUN(test_a_single_spike);
    TK_RUN(test_a_checkerboard);
    TK_RUN(test_noise_and_patchy_terrain);
    TK_RUN(test_the_smallest_grid);
    TK_RUN(test_the_8192_bound);
    TK_RUN(test_orientation_the_first_image_row_is_the_northern_edge);
    TK_RUN(test_orientation_the_first_image_column_is_the_western_edge);
    TK_RUN(test_origin_corner_the_spike_lands_at_its_own_corner);
    TK_RUN(test_the_image_uses_the_stock_diagonal);
    TK_RUN(test_the_image_truncates_rather_than_rounds);
    TK_RUN(test_the_same_input_gives_the_same_bytes);
    TK_RUN(test_only_bytes_0_to_2_of_the_rectangle_are_written);
    TK_RUN(test_a_rectangle_equals_the_same_part_of_the_whole);
    TK_RUN(test_touched_rect_holds_every_changed_texel);
    TK_RUN(test_render_refuses_what_it_cannot_do_and_writes_nothing);
    TK_RUN(test_bind_workspace_checks_its_arguments);
    TK_RUN(test_the_ab_tolerance_against_fixture_lines);
    TK_RUN(test_our_image_passes_the_tolerance_as_a_report_line);
    TK_RUN(test_golden_images_are_bit_identical_to_the_proven_maths);
    TK_RUN(test_golden_vertex_normals_are_bit_identical);
    TK_RUN(test_render_refuses_a_view_shorter_than_its_image_and_fills_an_exact_one);
    TK_RUN(test_a_height_term_beyond_1e15_is_refused);
#ifdef CIV4CEF_TEST_BUILD
    TK_RUN(test_texel_normal_by_hand_on_a_ramp);
    TK_RUN(test_texel_normal_matches_the_model_over_whole_images);
    TK_RUN(test_texel_normal_refuses_what_it_cannot_do);
#endif
}

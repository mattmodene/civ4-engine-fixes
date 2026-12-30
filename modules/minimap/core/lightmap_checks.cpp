// modules/minimap/core/lightmap_checks.cpp
//
// Purpose: the structural check of the lightmap's inputs (check_inputs) and the log words of its refusals
//          (refusal_word), split from lightmap.cpp so the module that only validates the engine's inputs
//          (engine_inputs.cpp) links these without the rendering code. Restricted subset; no allocation.
// Authors: Matt Modene (@mattmodene)

#include "modules/minimap/core/lightmap.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace minimap {

namespace {

// The most a face normal's height term, 255 * height_scale * cell, may be (check_inputs): its square, summed
// over three terms, is then about 1e30, well inside a float.
constexpr float kMaxNormalTerm = 1e15f;

}  // namespace

Refusal check_inputs(const Geometry& g, const Light& l) {
    if (g.a < kMinVertices || g.a > kMaxVertices || g.b < kMinVertices || g.b > kMaxVertices) {
        return Refusal::VertexCount;
    }
    const float ex = static_cast<float>(g.a - 1) * g.cell_x;
    const float ey = static_cast<float>(g.b - 1) * g.cell_y;
    if (!is_finite(g.cell_x) || !is_finite(g.cell_y) || !(g.cell_x > 0.0f) || !(g.cell_y > 0.0f) ||
        !is_finite(ex) || !is_finite(ey) || !is_finite(g.cell_x * g.cell_y)) {
        return Refusal::CellSize;
    }
    // The largest face-normal term is 255 * height_scale * cell: its square must stay far from overflow, or the
    // normaliser would see an infinite length and give the zero vector. Real values are about 1 * 11.25.
    const float widest = g.cell_x > g.cell_y ? g.cell_x : g.cell_y;
    if (!is_finite(g.height_scale) || !(g.height_scale > 0.0f) || !is_finite(g.height_scale * g.cell_x) ||
        !is_finite(g.height_scale * g.cell_y) || !(255.0f * g.height_scale * widest <= kMaxNormalTerm)) {
        return Refusal::HeightScale;
    }
    // The node origin is vertex (0, 0): the world rectangle's north-west corner (-ex/2, +ey/2), to one cell.
    if (!is_finite(g.origin_x) || !is_finite(g.origin_y) || abs_f(g.origin_x - ex * -0.5f) > g.cell_x ||
        abs_f(g.origin_y - ey * 0.5f) > g.cell_y) {
        return Refusal::Origin;
    }
    for (unsigned k = 0; k < 3; ++k) {
        if (!is_finite(l.ambient[k]) || !is_finite(l.diffuse[k]) || !is_finite(l.direction[k])) {
            return Refusal::Light;
        }
    }
    const float len = sqrt_f(l.direction[0] * l.direction[0] + l.direction[1] * l.direction[1] +
                             l.direction[2] * l.direction[2]);
    if (!(len >= 0.9f && len <= 1.1f)) {
        return Refusal::SunDirection;
    }
    return Refusal::None;
}

const char* refusal_word(Refusal r) {
    switch (r) {
        case Refusal::None:         return "none";
        case Refusal::VertexCount:  return "vertex-count";
        case Refusal::CellSize:     return "cell-size";
        case Refusal::HeightScale:  return "height-scale";
        case Refusal::Origin:       return "origin";
        case Refusal::Light:        return "light";
        case Refusal::SunDirection: return "sun-direction";
    }
    return "unknown";
}

}  // namespace minimap
}  // namespace civ4cef

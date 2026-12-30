// modules/minimap/core/oracle_engine.cpp
//
// Purpose: see oracle_engine.h. Empty unless CIV4CEF_TEST_BUILD is defined.
// Authors: Matt Modene (@mattmodene)

#ifdef CIV4CEF_TEST_BUILD

#include "modules/minimap/core/oracle_engine.h"

#include "modules/minimap/core/lightmap.h"

namespace civ4cef {
namespace minimap {

const char* oracle_follow_word(OracleFollow r) {
    switch (r) {
        case OracleFollow::None: return "none";
        case OracleFollow::NotReady: return "oracle-window-not-ready";
        case OracleFollow::Unreadable: return "oracle-window-unreadable";
        case OracleFollow::NotMasked: return "oracle-operand-not-masked";
        case OracleFollow::TargetMismatch: return "oracle-target-mismatch";
        case OracleFollow::GlobalMismatch: return "oracle-global-mismatch";
    }
    return "oracle-window-unreadable";
}

const char* oracle_refusal_word(OracleRefusal r) {
    switch (r) {
        case OracleRefusal::None: return "none";
        case OracleRefusal::NoImage: return "oracle-no-image";
        case OracleRefusal::CacheBusy: return "oracle-cache-busy";
        case OracleRefusal::TooLarge: return "oracle-too-large";
        case OracleRefusal::BuildFailed: return "oracle-build-failed";
        case OracleRefusal::CacheNotBuilt: return "oracle-cache-not-built";
        case OracleRefusal::NotWritable: return "oracle-not-writable";
        case OracleRefusal::NoReadAccess: return "oracle-unreadable";
        case OracleRefusal::NoMemory: return "oracle-no-memory";
    }
    return "oracle-unreadable";
}

namespace {


OracleFollow to_follow(FollowRefusal r) {
    switch (r) {
        case FollowRefusal::None: return OracleFollow::None;
        case FollowRefusal::NotReady: return OracleFollow::NotReady;
        case FollowRefusal::NotMasked: return OracleFollow::NotMasked;
        case FollowRefusal::TargetMismatch: return OracleFollow::TargetMismatch;
        case FollowRefusal::GlobalMismatch: return OracleFollow::GlobalMismatch;
        default: return OracleFollow::Unreadable;
    }
}

constexpr uint32_t kNormalCache = 0x5c;  // of the terrain object

// The two sources of the walk. Ours reads the drawn bytes and gives the module's own normal for the texel (texel_normal: the
// lightmap core's, from the height bytes alone, never the engine's); the engine's calls the sampler at the texel's
// world position (the lightmap's own mapping: the north-west corner plus one texel step) and lights the normal with the
// documented formula.
struct Walk {
    const OracleCalls* calls;
    const FillDone*    done;
    float              ex, ey;
    Workspace*         ws;   // the module's own lightmap workspace, for texel_normal
};

bool ours(void* c, uint32_t x, uint32_t y, OracleTexel* out) {
    const Walk& w = *static_cast<const Walk*>(c);
    const ImageView& v = *w.done->image;
    if (x >= w.done->plan->image_w || y >= w.done->plan->image_h) {
        return false;
    }
    const uint8_t* p = v.base + static_cast<size_t>(y) * v.stride + static_cast<size_t>(x) * v.bpp;
    const EngineInputs& in = *w.done->inputs;
    if (!texel_normal(in.geometry, in.heights, w.done->plan->image_w, w.done->plan->image_h, w.ws, x, y, out->normal)) {
        return false;
    }
    out->has_normal = true;
    out->rgb[0] = p[0];
    out->rgb[1] = p[1];
    out->rgb[2] = p[2];
    return true;
}

bool theirs(void* c, uint32_t x, uint32_t y, OracleTexel* out) {
    const Walk& w = *static_cast<const Walk*>(c);
    const EngineInputs& in = *w.done->inputs;
    const float sw = static_cast<float>(w.done->plan->image_w), sh = static_cast<float>(w.done->plan->image_h);
    const float pos[3] = {w.ex * -0.5f + static_cast<float>(x) * (w.ex / sw), w.ey * 0.5f + static_cast<float>(y) * (-w.ey / sh), 0.0f};
    float n[3] = {0.0f, 0.0f, 0.0f};
    if (!w.calls->sample(w.calls->context, in.terrain_object, pos, n)) {
        return false;
    }
    const Light& l = in.light;
    const float d = -(l.direction[0] * n[0] + l.direction[1] * n[1] + l.direction[2] * n[2]);
    out->has_normal = true;
    out->normal[0] = n[0];
    out->normal[1] = n[1];
    out->normal[2] = n[2];
    out->rgb[0] = light_channel(d, l.diffuse[0], l.ambient[0]);
    out->rgb[1] = light_channel(d, l.diffuse[1], l.ambient[1]);
    out->rgb[2] = light_channel(d, l.diffuse[2], l.ambient[2]);
    return true;
}

}  // namespace

OracleFollow follow_oracle(const EngineMemory& mem, const OracleWindows& w, OracleAddrs* out) {
    if (!w.call.ready || w.call.window == nullptr || !w.sampler.ready || !w.builder.ready || w.builder.window == nullptr ||
        w.call.address == 0 || w.sampler.address == 0 || w.builder.address == 0) {
        return OracleFollow::NotReady;
    }
    uint32_t builder = 0, sampler = 0, deleter = 0, ga = 0, gb = 0;
    FollowRefusal r = read_operand(mem, *w.call.window, w.call.address, kOracleBuilderCall, OperandKind::Rel32, &builder);
    if (r == FollowRefusal::None) {
        r = read_operand(mem, *w.call.window, w.call.address, kOracleSamplerCall, OperandKind::Rel32, &sampler);
    }
    if (r == FollowRefusal::None) {
        r = read_operand(mem, *w.call.window, w.call.address, kOracleGlobalA, OperandKind::Absolute, &ga);
    }
    if (r == FollowRefusal::None) {
        r = read_operand(mem, *w.call.window, w.call.address, kOracleGlobalB, OperandKind::Absolute, &gb);
    }
    if (r == FollowRefusal::None) {
        r = read_operand(mem, *w.builder.window, w.builder.address, kOracleBuilderDelete, OperandKind::Rel32, &deleter);
    }
    if (r != FollowRefusal::None) {
        return to_follow(r);
    }
    if (builder != w.builder.address || sampler != w.sampler.address) {
        return OracleFollow::TargetMismatch;
    }
    if (ga != w.terrain_global || gb != w.terrain_global) {
        return OracleFollow::GlobalMismatch;
    }
    out->sampler = sampler;
    out->builder = builder;
    out->deleter = deleter;
    return OracleFollow::None;
}

OracleRefusal run_engine_oracle(const OracleCalls& calls, const EngineMemory& mem, const EngineWrite& write, const FillDone& done,
                                const OracleConfig& config, const Allocator& alloc, OracleReport* report) {
    if (done.inputs == nullptr || done.image == nullptr || done.plan == nullptr || done.inputs->terrain_object == 0 ||
        done.plan->image_w == 0 || done.plan->image_h == 0) {
        return OracleRefusal::NoImage;
    }
    const EngineInputs& in = *done.inputs;
    const uint32_t T = in.terrain_object;
    const uint32_t* cache = static_cast<const uint32_t*>(mem.view(mem.context, T + kNormalCache, 4));
    if (cache == nullptr) {
        return OracleRefusal::NoReadAccess;
    }
    if (*cache != 0) {
        return OracleRefusal::CacheBusy;
    }
    if (write.writable == nullptr || write.writable(write.context, T + kNormalCache, 4) == nullptr) {
        return OracleRefusal::NotWritable;
    }
    // The estimate is the builder's whole need, not the final cache alone: its temporaries are (A+1)(B+1) vertices of
    // 24 bytes and the cache itself A*B vertices of 12, about 36 bytes a vertex (findings, "Per-vertex normals").
    // An allocation failure inside the engine's builder throws the engine's C++ exception through our frames, so the
    // bound is checked, in 64 bits, before the builder is called.
    const uint64_t va = in.geometry.a, vb = in.geometry.b;
    if ((va + 1u) * (vb + 1u) * 24u + va * vb * 12u > kOracleCacheBound) {
        return OracleRefusal::TooLarge;
    }
    // The module's own workspace (for texel_normal) is taken BEFORE the engine's builder runs: the builder's temporaries are the
    // peak of memory use, a failure here then has nothing of the engine's to undo, and the workspace is returned on every path
    // below.
    Workspace ws = {};
    const size_t ws_bytes = workspace_bytes(in.geometry.a);
    void* ws_mem = (alloc.alloc != nullptr && alloc.release != nullptr && ws_bytes != 0) ? alloc.alloc(alloc.context, ws_bytes) : nullptr;
    if (ws_mem == nullptr) {
        return OracleRefusal::NoMemory;
    }
    if (!bind_workspace(&ws, ws_mem, ws_bytes, in.geometry.a)) {
        alloc.release(alloc.context, ws_mem, ws_bytes);
        return OracleRefusal::NoMemory;
    }
    if (!calls.build(calls.context, T)) {
        alloc.release(alloc.context, ws_mem, ws_bytes);
        return OracleRefusal::BuildFailed;
    }
    cache = static_cast<const uint32_t*>(mem.view(mem.context, T + kNormalCache, 4));
    if (cache == nullptr) {
        alloc.release(alloc.context, ws_mem, ws_bytes);
        return OracleRefusal::NoReadAccess;
    }
    const uint32_t block = *cache;
    if (block == 0) {
        alloc.release(alloc.context, ws_mem, ws_bytes);
        return OracleRefusal::CacheNotBuilt;
    }
    Walk walk = {&calls, &done, static_cast<float>(in.geometry.a - 1) * in.geometry.cell_x,
                 static_cast<float>(in.geometry.b - 1) * in.geometry.cell_y, &ws};
    const OracleSource engine = {&theirs, &walk};
    const OracleSource mine = {&ours, &walk};
    // The vertex cells across and down, so the walk's stride avoids putting every sample at one fraction of its cell (0 when a
    // vertex count is below 2: no cell, nothing to take a fraction of).
    OracleConfig walk_config = config;
    walk_config.cells_x = in.geometry.a >= 2u ? in.geometry.a - 1u : 0u;
    walk_config.cells_y = in.geometry.b >= 2u ? in.geometry.b - 1u : 0u;
    *report = run_oracle(walk_config, done.plan->image_w, done.plan->image_h, engine, mine);
    alloc.release(alloc.context, ws_mem, ws_bytes);
    // The height bytes' range, the input both sides read (the relief evidence beside `nonflat`).
    if (in.heights != nullptr) {
        const size_t count = static_cast<size_t>(in.geometry.a) * in.geometry.b;
        uint8_t lo = 255, hi = 0;
        for (size_t k = 0; k < count; ++k) {
            const uint8_t h = in.heights[k];
            lo = h < lo ? h : lo;
            hi = h > hi ? h : hi;
        }
        report->height_min = lo;
        report->height_max = hi;
    }
    // Free the temporary cache and put the field back, so the next fill's structural check holds.
    calls.release(calls.context, block);
    uint32_t* field = static_cast<uint32_t*>(write.writable(write.context, T + kNormalCache, 4));
    if (field != nullptr) {
        *field = 0;
    }
    return OracleRefusal::None;
}

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_TEST_BUILD

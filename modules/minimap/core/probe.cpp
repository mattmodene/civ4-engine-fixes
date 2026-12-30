// modules/minimap/core/probe.cpp
//
// Purpose: see probe.h. Empty unless CIV4CEF_TEST_BUILD is defined.
// Authors: Matt Modene (@mattmodene)

#ifdef CIV4CEF_TEST_BUILD

#include "modules/minimap/core/probe.h"

#include "modules/minimap/core/oracle_engine.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace minimap {

namespace {

const char* const kNames[kProbeWindows] = {kWindowCreateTail, kWindowWrap,    kWindowCtor,
                                           kWindowFactory,    kWindowManager, kWindowKindOf,
                                           "testbuild-oracle-fill-sampler-call", "testbuild-oracle-terrain-sampler",
                                           "testbuild-oracle-terrain-normal-cache"};

const ProbeEdge kEdges[kProbeEdgeCount] = {
    {0, kTailCtor, 2, "create-tail->pixel-buffer-ctor"},
    {0, kTailWrap, 1, "create-tail->texture-wrap"},
    {0, kTailAlloc, -1, "create-tail->allocation"},
    {0, kTailFill, -1, "create-tail->fill"},
    {1, kWrapManager, 4, "texture-wrap->texture-manager-get"},
    {1, kWrapFactory, 3, "texture-wrap->texture-from-pixels"},
    {1, kWrapKindOf, 5, "texture-wrap->object-kind-of"},
    {4, kManagerAlloc, -1, "texture-manager-get->allocation"},
    {6, kOracleBuilderCall, 8, "fill-sampler-call->normal-cache-builder"},
    {6, kOracleSamplerCall, 7, "fill-sampler-call->terrain-sampler"},
    {8, kOracleBuilderDelete, -1, "normal-cache-builder->array-delete"},
};

// The in-function windows are anchored to the published window of the function they lie in.
const char* const kAnchors[kProbeWindows] = {kWindowCreate, nullptr, nullptr, nullptr, nullptr, nullptr, kWindowFill, nullptr, nullptr};

}  // namespace

const ProbeEdge* probe_edges() { return kEdges; }

const char* probe_window_name(uint32_t index) { return index < kProbeWindows ? kNames[index] : ""; }

const char* probe_anchor_name(uint32_t index) { return index < kProbeWindows ? kAnchors[index] : nullptr; }

bool probe_anchored_rva(uint32_t window_ref_rva, uint32_t anchor_ref_rva, uint32_t anchor_rva, uint32_t* out) {
    const int64_t at = static_cast<int64_t>(anchor_rva) + (static_cast<int64_t>(window_ref_rva) - static_cast<int64_t>(anchor_ref_rva));
    if (out == nullptr || at < 0 || at > 0xFFFFFFFFll) {
        return false;
    }
    *out = static_cast<uint32_t>(at);
    return true;
}

ProbeHit probe_scan(const ProbeMatch& match, const CivmlWindow& window, const TextRange& text, uint32_t stride) {
    ProbeHit hit = {0, 0};
    if (match.hit == nullptr || window.length == 0 || text.size < window.length) {
        return hit;
    }
    const uint64_t every = stride == 0 ? 1u : stride;
    const uint64_t first = (static_cast<uint64_t>(text.rva) + every - 1u) / every * every;  // the first multiple of stride
    const uint64_t last = static_cast<uint64_t>(text.rva) + (text.size - window.length);   // the last offset the window fits at
    if (first > last) {
        return hit;
    }
    const uint64_t total = (last - first) / every + 1u;
    const uint64_t step = total / 10u;  // offsets in a tenth of the scan (0 for a tiny one: silent)
    uint64_t       tenth = 0, next = step;
    for (uint64_t i = 0; i < total; ++i) {
        const uint32_t rva = static_cast<uint32_t>(first + i * every);
        if (match.hit(match.context, window, rva)) {
            if (hit.count == 0) {
                hit.first_rva = rva;
            }
            ++hit.count;
        }
        if (match.progress != nullptr && step != 0 && i + 1u == next && tenth < 9u) {
            ++tenth;
            next += step;
            match.progress(match.context, static_cast<uint32_t>(tenth) * 10u);
        }
    }
    return hit;
}

void probe_follow(const EngineMemory& mem, uint32_t base, const CivmlWindow* const windows[kProbeWindows],
                  const ProbeHit hits[kProbeWindows], ProbeEdgeResult results[kProbeEdgeCount]) {
    for (uint32_t i = 0; i < kProbeEdgeCount; ++i) {
        results[i] = {false, 0, false};
        const ProbeEdge& e = kEdges[i];
        if (hits[e.from].count != 1 || windows[e.from] == nullptr) {
            continue;
        }
        uint32_t target = 0;
        if (read_operand(mem, *windows[e.from], base + hits[e.from].first_rva, e.offset, OperandKind::Rel32, &target) !=
            FollowRefusal::None) {
            continue;
        }
        results[i].read = true;
        results[i].target = target;
        results[i].same = e.to >= 0 && hits[e.to].count == 1 && target == base + hits[e.to].first_rva;
    }
}

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_TEST_BUILD

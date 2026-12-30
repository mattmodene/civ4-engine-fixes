// modules/minimap/core/probe.h
//
// Purpose: the Steam probe, TEST BUILDS ONLY (owner decision of 2026-12-01). The direct create's six windows and the oracle's three
//          are published for the GOG exe only. This finds where each lies in a build that has none recorded, from the
//          running process, by the loader's own hash match: for every offset of the in-memory `.text` it asks the loader
//          to verify the window there (`site_verify`, read-only), counts the hits and keeps the first, then FOLLOWS the
//          call targets of the matched windows (the same operands direct_create.h and oracle_engine.h read) and reports
//          whether each target is the address another window matched at. It logs only window names, addresses and counts.
//          It writes nothing, calls nothing in the engine, attaches to nothing, and never reads a dump. A full scan is slow
//          (one hash per offset per window, minutes: see the cost note below); it runs only when the player's `probe-scan`
//          option is `true` (the cheaper default scan) or `full`, and the source of the windows is the GOG table (the masks
//          and hashes are the published ones). It logs a progress line at each tenth of every window's scan and the elapsed time.
//
//          Compiled only when CIV4CEF_TEST_BUILD is defined; check-no-oracle fails any DLL holding its marker or log words.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_MINIMAP_PROBE_H
#define CIV4CEF_MINIMAP_PROBE_H

#ifdef CIV4CEF_TEST_BUILD

#include <stdint.h>

#include "vendor/loader/lib/fixkit/pe_text.h"
#include "modules/minimap/core/direct_create.h"
#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace minimap {

constexpr uint32_t kProbeWindows = 9;  // tail, wrap, ctor, factory, manager, kind-of, oracle call, sampler, builder

// The loader's verification of `window` with its rva replaced by `rva` (true on a hit). The module's glue makes it with site_verify.
struct ProbeMatch {
    bool (*hit)(void* context, const CivmlWindow& window, uint32_t rva);
    void* context;
    // Optional: called with 10, 20, ... 90 as a scan passes that percent of its offsets (never with 100: the caller logs the
    // result), so a slow scan can say it is alive.
    void (*progress)(void* context, uint32_t percent) = nullptr;
};

// The `.text` section of the exe is found by the shared `find_text_section` (vendor/loader/lib/fixkit/pe_text.h), which also gives `TextRange`.

struct ProbeHit {
    uint32_t count;      // offsets at which the window verified
    uint32_t first_rva;  // the first of them (0 when count is 0)
};

// Every `stride`-th offset of `text` (the rvas that are multiples of `stride`; stride 1 is every offset) at which the window fits:
// asks `match.hit`. Counts without stopping, and reports each tenth of the offsets it will ask through `match.progress` when
// it is set. A stride of 0 is 1.
ProbeHit probe_scan(const ProbeMatch& match, const CivmlWindow& window, const civml::TextRange& text, uint32_t stride = 1);

// The scan's cost, and the two cheaper ways the default scan takes (measured: tests/minimap/bench_probe_scan.cpp). Hashing every
// offset of the Steam `.text` (6.65 million) for nine windows is about 60 million masked SHA-256 over 50 to 724 bytes. The default
// scan asks 16-aligned offsets only for the whole-function windows (the compilers pad function entries to 16: every GOG and
// every inferred Steam entry of these windows is), and asks the two in-function windows (the create's tail, the fill's sampler
// call) at the one rva their function's published position gives. `probe-scan = full` asks every offset of every window.
constexpr uint32_t kProbeFunctionAlign = 16;

// The window index's anchor, the name of a published window whose position in every build fixes the window's (it is inside that
// function, at the same distance from its start in both builds), or null for a whole-function window.
const char* probe_anchor_name(uint32_t index);

// The rva a window lies at when its anchor is at `anchor_rva` here and the window and anchor lie at `window_ref_rva` and
// `anchor_ref_rva` in the reference build: anchor_rva + (window_ref_rva - anchor_ref_rva). False when the distance or the sum does
// not fit in 32 bits.
bool probe_anchored_rva(uint32_t window_ref_rva, uint32_t anchor_ref_rva, uint32_t anchor_rva, uint32_t* out);

// One followed call edge of the matched windows.
struct ProbeEdge {
    uint32_t from;     // index of the window the operand is read from (0 .. kProbeWindows - 1)
    uint32_t offset;   // the operand's offset in that window
    int32_t  to;       // the window the target should be, or -1 for a routine with no window of its own
    const char* name;  // the edge's name, for the log
};

constexpr uint32_t kProbeEdgeCount = 11;
const ProbeEdge* probe_edges();
const char*      probe_window_name(uint32_t index);

struct ProbeEdgeResult {
    bool     read;       // the operand could be read (the window matched once and its operand is a wildcard run)
    uint32_t target;     // the address the operand names
    bool     same;       // the target is the first match of window `to` (false for a -1 edge)
};

// Follows every edge whose `from` window matched exactly once. `base` is the image base: addresses are base + rva.
void probe_follow(const EngineMemory& mem, uint32_t base, const CivmlWindow* const windows[kProbeWindows],
                  const ProbeHit hits[kProbeWindows], ProbeEdgeResult results[kProbeEdgeCount]);

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_TEST_BUILD

#endif  // CIV4CEF_MINIMAP_PROBE_H

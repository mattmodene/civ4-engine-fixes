// lib/fixkit/window_scan.h
//
// Purpose: the run-time scan of the exe's `.text` for one hashed window, shared by every module that has to find an engine
//          routine on a build whose table holds no verified RVA for it (CML-005 item 1: a fix-kit file, because more than
//          one module needs it). The agent-automation module scans for the two direct terrain-fill routines and the reset-trace test module for
//          `NiDX9Renderer::Recreate`, both on Steam, whose executable has no committed window. The scan asks a read-only
//          verification at every `stride`-th RVA of `.text` (the loader's `site_verify` with the window's RVA moved, which is
//          how `exe_window_hit` below asks it: the exe `CIVML_SITE_SCAN` is mod-DLL-only, SDK-001 11.9) and counts the matches;
//          a caller accepts a routine only when exactly one offset matched. Header only, no platform header, no library call,
//          restricted subset; tested natively in tests/fixkit/test_window_scan.cpp.
// Authors: Matt Modene (@mattmodene)

#ifndef CIVML_FIXKIT_WINDOW_SCAN_H
#define CIVML_FIXKIT_WINDOW_SCAN_H

#include <stdint.h>

#include "sdk/civml_sdk.h"

namespace civml {

// What a scan needs: one read-only verification of `window` at `rva` of the exe instead of its own.
struct WindowProbe {
    void* ctx;
    bool (*hit)(void* ctx, const CivmlWindow& window, uint32_t rva);
};

struct ScanResult {
    uint32_t count;      // offsets that matched
    uint32_t first_rva;  // the first of them (0 when none)
};

// Every `stride`-th rva of [text_rva, text_rva + text_size) at which the whole window fits (rvas that are multiples of
// `stride`; 0 is 1): asks `probe.hit`, counts without stopping.
inline ScanResult scan_window(const WindowProbe& probe, const CivmlWindow& window, uint32_t text_rva, uint32_t text_size,
                              uint32_t stride) {
    ScanResult r = {0, 0};
    if (stride == 0) {
        stride = 1;
    }
    if (window.length == 0 || window.length > text_size) {
        return r;
    }
    const uint64_t end = static_cast<uint64_t>(text_rva) + text_size - window.length;   // the last rva the window fits at
    uint64_t at = (static_cast<uint64_t>(text_rva) + stride - 1) / stride * stride;
    for (; at <= end; at += stride) {
        if (probe.hit(probe.ctx, window, static_cast<uint32_t>(at))) {
            if (r.count == 0) {
                r.first_rva = static_cast<uint32_t>(at);
            }
            ++r.count;
        }
    }
    return r;
}

// A scan that tells a miss from a refusal (live-run fix, 2026-12-14). The loader answers `site_verify` only inside one of
// its callbacks (module_init or a phase handler) from `code-ready` on; from anywhere else, a module's tick included, every call
// is CIVML_ERR_PHASE (civ4-mod-loader core/modhost.cpp `enter_call` and `tick_one`: a tick holds the entry flag with
// `callback_depth` 0). A plain bool scan counts those refusals as misses and reports `matches=0` after asking every offset, which
// is how the first Steam run's fill windows "missed" in 3 ms. This scan asks the loader's own status instead: CIVML_OK is a
// match, CIVML_ERR_MISMATCH a miss, and any other answer stops the scan at once and is reported, so a caller can say
// "refused" and not "missing".
struct WindowVerifier {
    void* ctx;
    CivmlStatus (*verify)(void* ctx, const CivmlWindow& window, uint32_t rva);
};

struct CheckedScan {
    uint32_t    count;      // offsets that matched
    uint32_t    first_rva;  // the first of them (0 when none)
    uint32_t    asked;      // candidate offsets asked
    CivmlStatus refused;    // CIVML_OK, else the first answer that was neither a match nor a miss (the scan stopped there)
};

inline CheckedScan scan_window_checked(const WindowVerifier& v, const CivmlWindow& window, uint32_t text_rva, uint32_t text_size,
                                       uint32_t stride) {
    CheckedScan r = {0, 0, 0, CIVML_OK};
    if (stride == 0) {
        stride = 1;
    }
    if (window.length == 0 || window.length > text_size) {
        return r;
    }
    const uint64_t end = static_cast<uint64_t>(text_rva) + text_size - window.length;
    uint64_t at = (static_cast<uint64_t>(text_rva) + stride - 1) / stride * stride;
    for (; at <= end; at += stride) {
        ++r.asked;
        const CivmlStatus st = v.verify(v.ctx, window, static_cast<uint32_t>(at));
        if (st == CIVML_OK) {
            if (r.count == 0) {
                r.first_rva = static_cast<uint32_t>(at);
            }
            ++r.count;
        } else if (st != CIVML_ERR_MISMATCH) {
            r.refused = st;
            break;
        }
    }
    return r;
}

// The loader's `site_verify` over the exe at `rva` instead of the window's own, its status as it answered: CIVML_OK when the
// hashed window matches there, CIVML_ERR_MISMATCH when it does not, CIVML_ERR_PHASE outside a loader callback or before
// `code-ready`. Read-only.
inline CivmlStatus exe_window_status(const CivmlHostApi* api, CivmlModule* self, const CivmlWindow& window, uint32_t rva) {
    CivmlWindow moved = window;
    moved.rva = rva;
    CivmlSite site = {};
    site.struct_size = sizeof site;
    site.image = CIVML_IMAGE_EXE;
    site.kind = CIVML_SITE_WINDOW;
    site.window = &moved;
    void* address = nullptr;
    return api->site_verify(self, &site, &address);
}

// The same as a bool: true when the hashed window matches there. Read-only; needs `code-ready` and a loader callback (any other
// answer is a miss here, which is right only where the caller runs inside one: the reset-trace module's module_init).
inline bool exe_window_hit(const CivmlHostApi* api, CivmlModule* self, const CivmlWindow& window, uint32_t rva) {
    return exe_window_status(api, self, window, rva) == CIVML_OK;
}

}  // namespace civml

#endif  // CIVML_FIXKIT_WINDOW_SCAN_H

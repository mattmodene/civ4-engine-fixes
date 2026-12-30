// modules/reset-trace/core/reset_trace.cpp
//
// Purpose: the portable core of the reset-trace test module (modules/reset-trace/core/reset_trace.h). Restricted subset.
// Authors: Matt Modene (@mattmodene)

#include "modules/reset-trace/core/reset_trace.h"

#ifdef CIV4CEF_TEST_BUILD

#include "vendor/loader/lib/fixkit/text.h"
#include "vendor/loader/lib/fixkit/window_scan.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace reset_trace {

namespace {

template <uint32_t N>
void copy_out(const Text<N>& t, char* out, uint32_t capacity) {
    if (out == nullptr || capacity == 0) {
        return;
    }
    uint32_t i = 0;
    for (; i + 1 < capacity && t.buf[i] != '\0'; ++i) {
        out[i] = t.buf[i];
    }
    out[i] = '\0';
}

void off(const Port& port, Off why, uint32_t detail) {
    char line[128];
    format_off(why, detail, line, sizeof line);
    port.log(port.ctx, CIVML_LOG_WARN, line);
}

}  // namespace

const char* off_word(Off why) {
    switch (why) {
        case Off::WindowMissing: return "window-missing";
        case Off::WindowAmbiguous: return "window-ambiguous";
        case Off::EntryOutsideText: return "entry-outside-text";
        case Off::DetourRefused: return "detour-refused";
        case Off::None: break;
    }
    return "none";
}

uint32_t reset_enter(ResetTrace* t) {
    ++t->open;
    return ++t->n;
}

void reset_exit(ResetTrace* t) {
    if (t->open != 0) {
        --t->open;
    }
}

void format_reset(uint32_t n, bool enter, char* out, uint32_t capacity) {
    Text<96> t;
    t.put("CIV4CEF-TEST-TRACE");
    t.put_u32(kResetField, n);
    t.put(enter ? " at=enter" : " at=exit");
    copy_out(t, out, capacity);
}

void format_off(Off why, uint32_t detail, char* out, uint32_t capacity) {
    Text<128> t;
    t.put("CIV4CEF-TEST-TRACE reset trace off reason=");
    t.put(off_word(why));
    if (why == Off::DetourRefused) {
        t.put_u32(" status=", detail);
    } else if (why == Off::WindowAmbiguous) {
        t.put_u32(" matches=", detail);
    }
    copy_out(t, out, capacity);
}

void format_on(bool by_table, uint32_t rva, char* out, uint32_t capacity) {
    Text<128> t;
    t.put("CIV4CEF-TEST-TRACE reset trace on window=");
    t.put(kWindowRecreate);
    t.put(by_table ? " by=table" : " by=scan");
    t.put_hex(" rva=", rva);
    copy_out(t, out, capacity);
}

bool register_trace(const Port& port, const TextRange& text, CivmlWindow* storage, void* replacement, void** original_out) {
    bool               this_build = false;
    const CivmlWindow* w = port.window(port.ctx, &this_build);
    if (w == nullptr) {
        off(port, Off::WindowMissing, 0);
        return false;
    }
    uint32_t rva = 0;
    bool     by_table = false;
    if (this_build && port.hit(port.ctx, *w, w->rva)) {
        rva = w->rva;
        by_table = true;
    } else {
        // Another build (or, unexpectedly, a table RVA that does not verify): the scan decides, exactly one match.
        const WindowProbe probe = {port.ctx, port.hit};
        const ScanResult  s = scan_window(probe, *w, text.rva, text.size, kScanStride);
        if (s.count == 0) {
            off(port, Off::WindowMissing, 0);
            return false;
        }
        if (s.count > 1) {
            off(port, Off::WindowAmbiguous, s.count);
            return false;
        }
        rva = s.first_rva;
    }
    // The located window, whole, lies inside the exe's `.text`.
    if (rva < text.rva || w->length > text.size || rva - text.rva > text.size - w->length) {
        off(port, Off::EntryOutsideText, 0);
        return false;
    }
    *storage = *w;
    storage->rva = rva;
    const CivmlStatus st = port.detour(port.ctx, storage, replacement, original_out);
    if (st != CIVML_OK) {
        off(port, Off::DetourRefused, st);
        return false;
    }
    char line[128];
    format_on(by_table, rva, line, sizeof line);
    port.log(port.ctx, CIVML_LOG_INFO, line);
    return true;
}

}  // namespace reset_trace
}  // namespace civ4cef

#endif  // CIV4CEF_TEST_BUILD

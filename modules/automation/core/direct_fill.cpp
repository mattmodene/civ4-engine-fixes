// modules/automation/core/direct_fill.cpp
//
// Purpose: the direct terrain-fill commands' location, guards and call (modules/automation/core/direct_fill.h). Restricted
//          subset.
// Authors: Matt Modene (@mattmodene)

#include "modules/automation/core/direct_fill.h"

#include "vendor/loader/lib/fixkit/text.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace automation {

namespace {

bool plausible(uint32_t v) {
    return v >= kLowestPlausible && v % 4u == 0;
}

}  // namespace

const char* fill_window_name(FillRoutine which) {
    return which == FillRoutine::Light ? kWindowFillLight : kWindowFillRebuild;
}

const char* fill_word(FillRefusal r) {
    switch (r) {
        case FillRefusal::None: return "called";
        case FillRefusal::Nested: return "nested";
        case FillRefusal::TextUnknown: return "text-unknown";
        case FillRefusal::WindowMissing: return "window-missing";
        case FillRefusal::WindowAmbiguous: return "window-ambiguous";
        case FillRefusal::EntryOutsideText: return "entry-outside-text";
        case FillRefusal::GlobalOutsideImage: return "global-outside-image";
        case FillRefusal::NotInGame: return "not-in-game";
        case FillRefusal::NoCreateFill: return "no-create-fill";
    }
    return "refused";
}

CheckedScan scan_text(const FillPort& port, const CivmlWindow& window, uint32_t text_rva, uint32_t text_size, uint32_t stride) {
    const WindowVerifier v = {port.ctx, port.verify};
    return scan_window_checked(v, window, text_rva, text_size, stride);
}

void DirectFill::log_located(FillRoutine which, const char* by, uint32_t matches, uint32_t rva, bool found,
                             const CheckedScan* scan) {
    LogText line;
    line.put("automation: window name=");
    line.put(fill_window_name(which));
    line.put(found ? " located by=" : " not-located by=");
    line.put(by);
    line.put_u32(" matches=", matches);
    if (found) {
        line.put_hex(" rva=", rva);
    } else if (scan != nullptr) {
        // What a live run needs to explain a miss: the stride, how many offsets were asked and, when the loader refused, its
        // status. Counts only: no byte of the exe.
        line.put_u32(" stride=", kScanStride);
        line.put_u32(" asked=", scan->asked);
        if (scan->refused != CIVML_OK) {
            line.put_u32(" refused=", scan->refused);
        }
    } else if (matches == 0 && by[0] == 'n') {
        line.put(" reason=not-scanned");
    }
    port_.log(port_.ctx, found ? CIVML_LOG_INFO : CIVML_LOG_WARN, line.buf);
}

void DirectFill::locate_all() {
    if (iface_ == nullptr || port_.window == nullptr || !iface_->known()) {
        return;
    }
    locate(FillRoutine::Light);
    locate(FillRoutine::Rebuild);
}

void DirectFill::locate(FillRoutine which) {
    const uint32_t i = static_cast<uint32_t>(which);
    if (state_[i] != Located::Unknown) {
        return;
    }
    bool               this_build = false;
    const CivmlWindow* w = port_.window(port_.ctx, fill_window_name(which), &this_build);
    const AddressRange image = iface_->image();
    const AddressRange text = iface_->text();
    if (w == nullptr) {
        state_[i] = Located::Missing;
        log_located(which, "table", 0, 0, false, nullptr);
        return;
    }
    CivmlStatus at_table = CIVML_ERR_MISMATCH;
    if (this_build) {
        at_table = port_.verify(port_.ctx, *w, w->rva);
    }
    if (at_table == CIVML_OK) {
        state_[i] = Located::Found;
        entry_[i] = image.begin + w->rva;
        log_located(which, "table", 1, w->rva, true, nullptr);
    } else if (at_table != CIVML_ERR_MISMATCH) {
        // The loader refused the table check itself: unknown still, retried at the next locate.
        const CheckedScan none = {0, 0, 0, at_table};
        log_located(which, "table", 0, 0, false, &none);
        return;
    } else {
        // Another build (or, unexpectedly, a table RVA that does not verify): the scan decides.
        const CheckedScan s = scan_text(port_, *w, static_cast<uint32_t>(text.begin - image.begin),
                                        static_cast<uint32_t>(text.end - text.begin), kScanStride);
        if (s.refused != CIVML_OK) {
            log_located(which, "scan", s.count, 0, false, &s);
            return;   // unknown still: a refused scan says nothing about the window
        }
        state_[i] = s.count == 1 ? Located::Found : (s.count == 0 ? Located::Missing : Located::Ambiguous);
        if (s.count == 1) {
            entry_[i] = image.begin + s.first_rva;
        }
        log_located(which, "scan", s.count, s.first_rva, s.count == 1, &s);
    }
    if (state_[i] == Located::Found) {
        // The `.text` check on the resolved entry: the entry and its whole window lie in the exe's code.
        const uintptr_t at = entry_[i];
        if (!iface_->in_text(at) || w->length > text.end - at) {
            entry_[i] = 0;
            state_[i] = Located::OutsideText;
        }
    }
}

FillRefusal DirectFill::located(FillRoutine which, uintptr_t* entry) {
    const uint32_t i = static_cast<uint32_t>(which);
    if (state_[i] == Located::Unknown) {
        log_located(which, "none", 0, 0, false, nullptr);
    }
    switch (state_[i]) {
        case Located::Found: *entry = entry_[i]; return FillRefusal::None;
        case Located::Ambiguous: return FillRefusal::WindowAmbiguous;
        case Located::OutsideText: return FillRefusal::EntryOutsideText;
        case Located::Missing:
        case Located::Unknown: break;
    }
    return FillRefusal::WindowMissing;
}

bool DirectFill::read(uintptr_t address, uint32_t* out) const {
    return port_.read_u32(port_.ctx, address, out);
}

FillRefusal DirectFill::guard(uintptr_t entry) const {
    uint32_t global = 0;
    if (!read(entry + kGlobalOperandOffset, &global) || !iface_->in_image(global, 4)) {
        return FillRefusal::GlobalOutsideImage;
    }
    uint32_t p = 0, tg = 0, t = 0, holder = 0;
    if (!read(global, &p) || !plausible(p) || p > 0xFFFFFFFFu - kTerrainGraphicsField ||
        !read(p + kTerrainGraphicsField, &tg) || !plausible(tg) || tg > 0xFFFFFFFFu - kHolderField ||
        !read(tg + kTerrainObjectField, &t) || !plausible(t) ||
        !read(tg + kHolderField, &holder) || !plausible(holder) || holder > 0xFFFFFFFFu - kHolderTextureField) {
        return FillRefusal::NotInGame;
    }
    uint32_t texture = 0, pixels = 0;
    if (!read(holder + kHolderTextureField, &texture) || !plausible(texture) || texture > 0xFFFFFFFFu - kTexturePixelsField ||
        !read(texture + kTexturePixelsField, &pixels) || !plausible(pixels)) {
        return FillRefusal::NoCreateFill;
    }
    return FillRefusal::None;
}

FillRefusal DirectFill::run(FillRoutine which) {
    if (in_call_) {
        return FillRefusal::Nested;
    }
    if (iface_ == nullptr || port_.window == nullptr || !iface_->known()) {
        return FillRefusal::TextUnknown;
    }
    uintptr_t entry = 0;
    FillRefusal r = located(which, &entry);
    if (r == FillRefusal::None) {
        r = guard(entry);
    }
    if (r != FillRefusal::None) {
        return r;
    }
    in_call_ = true;
    ++calls_;
    port_.invoke(port_.ctx, entry);
    in_call_ = false;
    return FillRefusal::None;
}

}  // namespace automation
}  // namespace civ4cef

// modules/automation/core/iface.cpp
//
// Purpose: the checked calls through the exe's utility interface (modules/automation/core/iface.h). Restricted subset.
// Authors: Matt Modene (@mattmodene)

#include "modules/automation/core/iface.h"

#include "vendor/loader/lib/fixkit/engine_call.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace automation {

const char* iface_word(IfaceRefusal r) {
    switch (r) {
        case IfaceRefusal::None: return "called";   // the call returned; the module observes nothing about the game
        case IfaceRefusal::NotCaptured: return "interface-not-captured";
        case IfaceRefusal::TextUnknown: return "text-unknown";
        case IfaceRefusal::VtableOutsideText: return "vtable-outside-text";
        case IfaceRefusal::InterfaceNull: return "interface-null";
        case IfaceRefusal::VtableOutsideImage: return "vtable-outside-image";
        case IfaceRefusal::SlotOutOfRange: return "slot-out-of-range";
    }
    return "refused";
}

IfaceRefusal ExeInterface::ready(void** self) const {
    void* const held = utility();   // the one read of the held pointer for this call
    if (held == nullptr) {
        return IfaceRefusal::NotCaptured;
    }
    if (!known()) {
        return IfaceRefusal::TextUnknown;
    }
    *self = held;
    return IfaceRefusal::None;
}

IfaceRefusal ExeInterface::entry(const void* object, uint32_t slot, uint32_t slots, uintptr_t* out) const {
    if (!known()) {
        return IfaceRefusal::TextUnknown;
    }
    if (object == nullptr) {
        return IfaceRefusal::InterfaceNull;
    }
    if (slot >= slots) {
        return IfaceRefusal::SlotOutOfRange;
    }
    // The object's first word is its vtable (the exe's own, an array of function addresses in its read-only data). It is
    // checked before anything is read through it: aligned, and the words up to the slot inside the exe's image.
    const uintptr_t vtable = *static_cast<const uintptr_t*>(object);
    const uintptr_t words = (static_cast<uintptr_t>(slot) + 1u) * sizeof(uintptr_t);
    if (vtable % alignof(uintptr_t) != 0 || !in_image(vtable, words)) {
        return IfaceRefusal::VtableOutsideImage;
    }
    const uintptr_t target = reinterpret_cast<const uintptr_t*>(vtable)[slot];
    if (!in_text(target)) {
        return IfaceRefusal::VtableOutsideText;
    }
    *out = target;
    return IfaceRefusal::None;
}

namespace {

// One checked getter of the utility interface: `bool f()`, through the snapshot `self`.
IfaceRefusal call_bool(const ExeInterface& x, void* self, uint32_t slot, bool* out) {
    uintptr_t fn = 0;
    const IfaceRefusal r = x.entry(self, slot, kUtilitySlots, &fn);
    if (r != IfaceRefusal::None) {
        return r;
    }
    *out = reinterpret_cast<ThiscallFn<bool>>(fn)(self);
    return IfaceRefusal::None;
}

}  // namespace

IfaceRefusal ExeInterface::is_game_active(bool* out) const {
    void* self = nullptr;
    const IfaceRefusal r = ready(&self);
    return r != IfaceRefusal::None ? r : call_bool(*this, self, kSlotIsGameActive, out);
}

IfaceRefusal ExeInterface::world_builder_mode(bool* out) const {
    void* self = nullptr;
    const IfaceRefusal r = ready(&self);
    return r != IfaceRefusal::None ? r : call_bool(*this, self, kSlotGetWorldBuilderMode, out);
}

IfaceRefusal ExeInterface::set_done(bool done) const {
    void* self = nullptr;
    uintptr_t fn = 0;
    IfaceRefusal r = ready(&self);
    if (r == IfaceRefusal::None) {
        r = entry(self, kSlotSetDone, kUtilitySlots, &fn);
    }
    if (r == IfaceRefusal::None) {
        reinterpret_cast<ThiscallFn<void, bool>>(fn)(self, done);
    }
    return r;
}

IfaceRefusal ExeInterface::quick_load() const {
    void* self = nullptr;
    uintptr_t fn = 0;
    IfaceRefusal r = ready(&self);
    if (r == IfaceRefusal::None) {
        r = entry(self, kSlotQuickLoad, kUtilitySlots, &fn);
    }
    if (r == IfaceRefusal::None) {
        reinterpret_cast<ThiscallFn<void>>(fn)(self);
    }
    return r;
}

IfaceRefusal ExeInterface::screen_entry(uint32_t slot, void** screen, uintptr_t* fn) const {
    void* self = nullptr;
    uintptr_t getter = 0;
    IfaceRefusal r = ready(&self);
    if (r == IfaceRefusal::None) {
        r = entry(self, kSlotGetInterfaceIFace, kUtilitySlots, &getter);
    }
    if (r != IfaceRefusal::None) {
        return r;
    }
    void* object = reinterpret_cast<ThiscallFn<void*>>(getter)(self);
    if (object == nullptr) {
        return IfaceRefusal::InterfaceNull;
    }
    uintptr_t target = 0;
    r = entry(object, slot, kInterfaceSlots, &target);
    if (r == IfaceRefusal::None) {
        *screen = object;
        *fn = target;
    }
    return r;
}

IfaceRefusal ExeInterface::exiting_to_main_menu(const char* load_file) const {
    void* screen = nullptr;
    uintptr_t fn = 0;
    const IfaceRefusal r = screen_entry(kSlotExitingToMainMenu, &screen, &fn);
    if (r == IfaceRefusal::None) {
        reinterpret_cast<ThiscallFn<void, const char*>>(fn)(screen, load_file);
    }
    return r;
}

IfaceRefusal ExeInterface::clear_queued_popups() const {
    void* screen = nullptr;
    uintptr_t fn = 0;
    const IfaceRefusal r = screen_entry(kSlotClearQueuedPopups, &screen, &fn);
    if (r == IfaceRefusal::None) {
        reinterpret_cast<ThiscallFn<void>>(fn)(screen);
    }
    return r;
}

IfaceRefusal ExeInterface::popup_up(bool* out) const {
    void* screen = nullptr;
    uintptr_t fn = 0;
    const IfaceRefusal r = screen_entry(kSlotIsPopupUp, &screen, &fn);
    if (r == IfaceRefusal::None) {
        *out = reinterpret_cast<ThiscallFn<bool>>(fn)(screen);
    }
    return r;
}

IfaceRefusal ExeInterface::popup_queued(bool* out) const {
    void* screen = nullptr;
    uintptr_t fn = 0;
    const IfaceRefusal r = screen_entry(kSlotIsPopupQueued, &screen, &fn);
    if (r == IfaceRefusal::None) {
        *out = reinterpret_cast<ThiscallFn<bool>>(fn)(screen);
    }
    return r;
}

}  // namespace automation
}  // namespace civ4cef

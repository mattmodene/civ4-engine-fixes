// tests/automation/fake_iface.h
//
// Purpose: a FAKE of the exe's utility interface and of its screen-interface object for the native tests of the
//          agent-automation module (test_iface.cpp, test_command.cpp, test_module.cpp): two objects whose first word is a
//          vtable of host functions at the slots modules/automation/core/iface.h names, every other slot zero. The functions
//          record each call. `text_around()` is the range of exactly those functions, so a test states the exe's `.text` as
//          including them, or moves one edge to leave one out; `image_around()` is the range of exactly the two vtables, which
//          a test states as the exe's image (in the game the vtables lie in the exe's read-only data). Synthetic: no byte of
//          the game, no published header text.
//          On the 64-bit test host CIVML_THISCALL is empty, so a fake is a plain function whose first argument is `this`.
//          Header-only, one test binary at a time.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_TESTS_AUTOMATION_FAKE_IFACE_H
#define CIV4CEF_TESTS_AUTOMATION_FAKE_IFACE_H

#include <stdint.h>
#include <string.h>

#include "modules/automation/core/iface.h"
#include "vendor/loader/sdk/civml_thiscall.h"

namespace fakeiface {

using civ4cef::automation::AddressRange;

struct Object {
    const uintptr_t* vtable;
};

struct State {
    bool     game_active = false;
    bool     world_builder = false;
    bool     screen_null = false;     // getInterfaceIFace answers null
    uint32_t active_calls = 0;
    uint32_t world_builder_calls = 0;
    uint32_t done_calls = 0;
    bool     done_value = false;
    uint32_t quick_load_calls = 0;
    uint32_t getter_calls = 0;
    uint32_t exit_calls = 0;
    const char* exit_path = reinterpret_cast<const char*>(1);   // what exitingToMainMenu was handed (1: never called)
    const void* last_self = nullptr;
    // The popup entries of the screen-interface object (core/iface.h kSlotIsPopupUp, kSlotIsPopupQueued, kSlotClearQueuedPopups)
    bool     popup_up_value = false;       // what isPopupUp answers (the clear does not change it: a modal popup stays)
    bool     popup_queued_value = false;   // what isPopupQueued answers until the queue is cleared
    uint32_t clear_calls = 0;
    uint32_t popup_up_calls = 0;
    uint32_t popup_queued_calls = 0;
    uint32_t total() const {
        return active_calls + world_builder_calls + done_calls + quick_load_calls + getter_calls + exit_calls + clear_calls + popup_up_calls +
               popup_queued_calls;
    }
};

inline State g;
inline uintptr_t g_utility_vt[civ4cef::automation::kUtilitySlots];
inline uintptr_t g_screen_vt[civ4cef::automation::kInterfaceSlots];
inline Object g_utility = {g_utility_vt};
inline Object g_screen = {g_screen_vt};

inline bool CIVML_THISCALL is_game_active(void* self) {
    g.last_self = self;
    ++g.active_calls;
    return g.game_active;
}
inline bool CIVML_THISCALL world_builder_mode(void* self) {
    g.last_self = self;
    ++g.world_builder_calls;
    return g.world_builder;
}
inline void CIVML_THISCALL set_done(void* self, bool done) {
    g.last_self = self;
    ++g.done_calls;
    g.done_value = done;
}
inline void CIVML_THISCALL quick_load(void* self) {
    g.last_self = self;
    ++g.quick_load_calls;
}
inline void* CIVML_THISCALL get_interface(void* self) {
    g.last_self = self;
    ++g.getter_calls;
    return g.screen_null ? nullptr : &g_screen;
}
inline void CIVML_THISCALL exiting_to_main_menu(void* self, const char* path) {
    g.last_self = self;
    ++g.exit_calls;
    g.exit_path = path;
}

inline void CIVML_THISCALL clear_queued_popups(void* self) {
    g.last_self = self;
    ++g.clear_calls;
    g.popup_queued_value = false;
}
inline bool CIVML_THISCALL is_popup_up(void* self) {
    g.last_self = self;
    ++g.popup_up_calls;
    return g.popup_up_value;
}
inline bool CIVML_THISCALL is_popup_queued(void* self) {
    g.last_self = self;
    ++g.popup_queued_calls;
    return g.popup_queued_value;
}

template <class F>
uintptr_t addr(F* fn) {
    return reinterpret_cast<uintptr_t>(fn);
}

// Fills both vtables and clears the record.
inline void reset() {
    using namespace civ4cef::automation;
    g = State();
    memset(g_utility_vt, 0, sizeof g_utility_vt);
    memset(g_screen_vt, 0, sizeof g_screen_vt);
    g_utility.vtable = g_utility_vt;
    g_screen.vtable = g_screen_vt;
    g_utility_vt[kSlotGetInterfaceIFace] = addr(&get_interface);
    g_utility_vt[kSlotIsGameActive] = addr(&is_game_active);
    g_utility_vt[kSlotGetWorldBuilderMode] = addr(&world_builder_mode);
    g_utility_vt[kSlotSetDone] = addr(&set_done);
    g_utility_vt[kSlotQuickLoad] = addr(&quick_load);
    g_screen_vt[kSlotExitingToMainMenu] = addr(&exiting_to_main_menu);
    g_screen_vt[kSlotClearQueuedPopups] = addr(&clear_queued_popups);
    g_screen_vt[kSlotIsPopupUp] = addr(&is_popup_up);
    g_screen_vt[kSlotIsPopupQueued] = addr(&is_popup_queued);
}

// The tightest range holding every fake function: [lowest, highest + 1).
inline AddressRange text_around() {
    const uintptr_t a[9] = {addr(&get_interface), addr(&is_game_active),
                            addr(&world_builder_mode), addr(&set_done),
                            addr(&quick_load), addr(&exiting_to_main_menu),
                            addr(&clear_queued_popups), addr(&is_popup_up), addr(&is_popup_queued)};
    AddressRange t = {a[0], a[0] + 1};
    for (const uintptr_t v : a) {
        t.begin = v < t.begin ? v : t.begin;
        t.end = v + 1 > t.end ? v + 1 : t.end;
    }
    return t;
}

// A range that holds none of them (a page far below every function of the test binary).
inline AddressRange text_elsewhere() {
    return AddressRange{0x1000, 0x2000};
}

// The tightest range holding both vtables whole: the stand-in for the exe's image.
inline AddressRange image_around() {
    const uintptr_t u = addr(g_utility_vt), s = addr(g_screen_vt);
    const uintptr_t ue = u + sizeof g_utility_vt, se = s + sizeof g_screen_vt;
    return AddressRange{u < s ? u : s, ue > se ? ue : se};
}

}  // namespace fakeiface

#endif  // CIV4CEF_TESTS_AUTOMATION_FAKE_IFACE_H

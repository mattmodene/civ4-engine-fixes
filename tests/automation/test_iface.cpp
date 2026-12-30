// tests/automation/test_iface.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the agent-automation module's hold on the exe's utility interface
//          (modules/automation/core/iface.h, CEF-005 item 10) against a fake interface (fake_iface.h): nothing is called
//          before a pointer is captured or while the exe's `.text` is unknown; every call checks the vtable entry it will
//          call against `.text` first and refuses, calling nothing, when the entry lies outside it (both edges of the range,
//          a null vtable, a zero entry); the screen-interface object's entry is checked too, and a null one is refused; each
//          call reaches the right slot with the right argument and the object as `this`.
// Authors: Matt Modene (@mattmodene)

#include "fake_iface.h"
#include "modules/automation/core/iface.h"
#include "vendor/loader/tests/native/testkit.h"

namespace {

using namespace civ4cef::automation;
using fakeiface::g;

ExeInterface held(AddressRange text) {
    fakeiface::reset();
    ExeInterface x;
    x.set_exe(fakeiface::image_around(), text);
    x.capture(&fakeiface::g_utility);
    return x;
}

void test_nothing_is_called_before_a_pointer_is_captured() {
    fakeiface::reset();
    ExeInterface x;
    x.set_exe(fakeiface::image_around(), fakeiface::text_around());
    bool b = true;
    TK_CHECK(!x.captured());
    TK_CHECK(x.is_game_active(&b) == IfaceRefusal::NotCaptured);
    TK_CHECK(x.world_builder_mode(&b) == IfaceRefusal::NotCaptured);
    TK_CHECK(x.set_done(true) == IfaceRefusal::NotCaptured);
    TK_CHECK(x.quick_load() == IfaceRefusal::NotCaptured);
    TK_CHECK(x.exiting_to_main_menu(nullptr) == IfaceRefusal::NotCaptured);
    TK_CHECK_EQ(g.total(), 0u);
    TK_CHECK(b);   // untouched
    TK_CHECK(strcmp(iface_word(IfaceRefusal::NotCaptured), "interface-not-captured") == 0);
    // The success word says only that the call was made: the module observes nothing about the game (owner, 2026-12-08).
    TK_CHECK(strcmp(iface_word(IfaceRefusal::None), "called") == 0);
}

void test_a_null_capture_releases_the_pointer() {
    ExeInterface x = held(fakeiface::text_around());
    TK_CHECK(x.captured());
    TK_CHECK_EQ(x.captures(), 1u);
    x.capture(nullptr);
    TK_CHECK(!x.captured());
    TK_CHECK(x.set_done(true) == IfaceRefusal::NotCaptured);
    TK_CHECK_EQ(g.total(), 0u);
}

void test_nothing_is_called_while_the_text_is_unknown() {
    ExeInterface x = held(AddressRange{0, 0});
    bool b = false;
    TK_CHECK(x.is_game_active(&b) == IfaceRefusal::TextUnknown);
    TK_CHECK(x.set_done(true) == IfaceRefusal::TextUnknown);
    TK_CHECK(x.quick_load() == IfaceRefusal::TextUnknown);
    TK_CHECK(x.exiting_to_main_menu(nullptr) == IfaceRefusal::TextUnknown);
    TK_CHECK_EQ(g.total(), 0u);
    uintptr_t e = 7;
    TK_CHECK(x.entry(&fakeiface::g_utility, kSlotSetDone, kUtilitySlots, &e) == IfaceRefusal::TextUnknown);
    TK_CHECK_EQ(e, 7u);
    TK_CHECK(strcmp(iface_word(IfaceRefusal::TextUnknown), "text-unknown") == 0);
    // An unknown image is unknown too, whatever `.text` says: the vtable could not be checked.
    x.set_exe(AddressRange{0, 0}, fakeiface::text_around());
    TK_CHECK(x.set_done(true) == IfaceRefusal::TextUnknown);
    TK_CHECK(x.entry(&fakeiface::g_utility, kSlotSetDone, kUtilitySlots, &e) == IfaceRefusal::TextUnknown);
    TK_CHECK_EQ(g.total(), 0u);
}

// CEF-005 item 10 acceptance: a fake interface whose vtable lies outside `.text` is refused, and nothing is called.
void test_a_vtable_outside_the_text_is_refused_and_nothing_is_called() {
    ExeInterface x = held(fakeiface::text_elsewhere());
    bool b = true;
    TK_CHECK(x.is_game_active(&b) == IfaceRefusal::VtableOutsideText);
    TK_CHECK(x.world_builder_mode(&b) == IfaceRefusal::VtableOutsideText);
    TK_CHECK(x.set_done(true) == IfaceRefusal::VtableOutsideText);
    TK_CHECK(x.quick_load() == IfaceRefusal::VtableOutsideText);
    TK_CHECK(x.exiting_to_main_menu("x") == IfaceRefusal::VtableOutsideText);
    TK_CHECK_EQ(g.total(), 0u);
    TK_CHECK(b);
    TK_CHECK(strcmp(iface_word(IfaceRefusal::VtableOutsideText), "vtable-outside-text") == 0);
}

// Both edges of the range: the first byte of `.text` is inside, the byte at its end is not.
void test_the_text_range_is_inclusive_at_its_start_and_exclusive_at_its_end() {
    fakeiface::reset();
    const uintptr_t target = fakeiface::g_utility_vt[kSlotSetDone];
    const AddressRange image = fakeiface::image_around();
    ExeInterface x;
    x.capture(&fakeiface::g_utility);
    uintptr_t e = 0;
    x.set_exe(image, AddressRange{target, target + 1});
    TK_CHECK(x.entry(&fakeiface::g_utility, kSlotSetDone, kUtilitySlots, &e) == IfaceRefusal::None);
    TK_CHECK_EQ(e, target);
    x.set_exe(image, AddressRange{target - 16, target});
    e = 0;
    TK_CHECK(x.entry(&fakeiface::g_utility, kSlotSetDone, kUtilitySlots, &e) == IfaceRefusal::VtableOutsideText);
    TK_CHECK_EQ(e, 0u);
    x.set_exe(image, AddressRange{target + 1, target + 64});
    TK_CHECK(x.entry(&fakeiface::g_utility, kSlotSetDone, kUtilitySlots, &e) == IfaceRefusal::VtableOutsideText);
    TK_CHECK(x.set_done(true) == IfaceRefusal::VtableOutsideText);
    TK_CHECK_EQ(g.done_calls, 0u);
    x.set_exe(image, AddressRange{target, target});   // empty: unknown, not "everything"
    TK_CHECK(x.entry(&fakeiface::g_utility, kSlotSetDone, kUtilitySlots, &e) == IfaceRefusal::TextUnknown);
}

// Review L1: the vtable pointer itself is checked before anything is read through it. The words of the whole table up to
// and including the slot must lie inside the exe's image: the first word of the table at the image's start, the slot's word
// ending exactly at the image's end, are inside; one word short at either edge is not, and nothing is read or called.
void test_the_vtable_itself_must_lie_inside_the_exe_image() {
    fakeiface::reset();
    const uintptr_t vt = reinterpret_cast<uintptr_t>(fakeiface::g_utility_vt);
    const uintptr_t slot_end = vt + (kSlotSetDone + 1) * sizeof(uintptr_t);
    ExeInterface x;
    x.capture(&fakeiface::g_utility);
    const AddressRange text = fakeiface::text_around();
    uintptr_t e = 0;
    x.set_exe(AddressRange{vt, slot_end}, text);   // exactly the words up to the slot
    TK_CHECK(x.entry(&fakeiface::g_utility, kSlotSetDone, kUtilitySlots, &e) == IfaceRefusal::None);
    x.set_exe(AddressRange{vt + sizeof(uintptr_t), slot_end + 64}, text);   // the table starts one word before the image
    TK_CHECK(x.entry(&fakeiface::g_utility, kSlotSetDone, kUtilitySlots, &e) == IfaceRefusal::VtableOutsideImage);
    x.set_exe(AddressRange{vt, slot_end - 1}, text);   // the slot's word ends one byte past the image
    TK_CHECK(x.entry(&fakeiface::g_utility, kSlotSetDone, kUtilitySlots, &e) == IfaceRefusal::VtableOutsideImage);
    TK_CHECK(x.set_done(true) == IfaceRefusal::VtableOutsideImage);
    TK_CHECK_EQ(g.total(), 0u);
    // A vtable pointer that is not word-aligned is refused, never read.
    fakeiface::Object odd = {reinterpret_cast<const uintptr_t*>(vt + 1)};
    x.set_exe(AddressRange{vt, vt + sizeof fakeiface::g_utility_vt}, text);
    x.capture(&odd);
    TK_CHECK(x.entry(&odd, kSlotSetDone, kUtilitySlots, &e) == IfaceRefusal::VtableOutsideImage);
    TK_CHECK(strcmp(iface_word(IfaceRefusal::VtableOutsideImage), "vtable-outside-image") == 0);
}

// Review M1: a slot at or past the interface's own count of virtual functions is refused before the vtable is read.
void test_a_slot_past_the_interface_s_count_is_refused() {
    ExeInterface x = held(fakeiface::text_around());
    fakeiface::g_utility_vt[kUtilitySlots - 1] = fakeiface::addr(&fakeiface::quick_load);
    uintptr_t e = 0;
    TK_CHECK(x.entry(&fakeiface::g_utility, kUtilitySlots - 1, kUtilitySlots, &e) == IfaceRefusal::None);
    e = 0;
    TK_CHECK(x.entry(&fakeiface::g_utility, kUtilitySlots, kUtilitySlots, &e) == IfaceRefusal::SlotOutOfRange);
    TK_CHECK_EQ(e, 0u);
    TK_CHECK(x.entry(&fakeiface::g_screen, kInterfaceSlots, kInterfaceSlots, &e) == IfaceRefusal::SlotOutOfRange);
    TK_CHECK(strcmp(iface_word(IfaceRefusal::SlotOutOfRange), "slot-out-of-range") == 0);
    TK_CHECK_EQ(g.total(), 0u);
}

void test_a_zero_entry_or_a_null_vtable_is_refused() {
    ExeInterface x = held(AddressRange{1, ~static_cast<uintptr_t>(0)});   // a range that holds every address but 0 and the top
    fakeiface::g_utility_vt[kSlotQuickLoad] = 0;
    TK_CHECK(x.quick_load() == IfaceRefusal::VtableOutsideText);
    TK_CHECK_EQ(g.quick_load_calls, 0u);
    fakeiface::Object no_vtable = {nullptr};
    x.capture(&no_vtable);
    TK_CHECK(x.set_done(true) == IfaceRefusal::VtableOutsideImage);   // a null table lies in no image
    TK_CHECK_EQ(g.total(), 0u);
}

void test_the_getters_reach_their_slots_with_the_object_as_this() {
    ExeInterface x = held(fakeiface::text_around());
    g.game_active = true;
    bool active = false;
    bool wb = true;
    TK_CHECK(x.is_game_active(&active) == IfaceRefusal::None);
    TK_CHECK(active);
    TK_CHECK_EQ(g.active_calls, 1u);
    TK_CHECK(g.last_self == &fakeiface::g_utility);
    TK_CHECK(x.world_builder_mode(&wb) == IfaceRefusal::None);
    TK_CHECK(!wb);
    TK_CHECK_EQ(g.world_builder_calls, 1u);
    TK_CHECK_EQ(g.total(), 2u);
}

void test_set_done_and_quick_load_reach_their_slots() {
    ExeInterface x = held(fakeiface::text_around());
    TK_CHECK(x.set_done(true) == IfaceRefusal::None);
    TK_CHECK_EQ(g.done_calls, 1u);
    TK_CHECK(g.done_value);
    TK_CHECK(x.quick_load() == IfaceRefusal::None);
    TK_CHECK_EQ(g.quick_load_calls, 1u);
    TK_CHECK_EQ(g.total(), 2u);
}

void test_exiting_to_main_menu_goes_through_the_screen_interface_with_the_path() {
    ExeInterface x = held(fakeiface::text_around());
    TK_CHECK(x.exiting_to_main_menu(nullptr) == IfaceRefusal::None);
    TK_CHECK_EQ(g.getter_calls, 1u);
    TK_CHECK_EQ(g.exit_calls, 1u);
    TK_CHECK(g.exit_path == nullptr);
    TK_CHECK(g.last_self == &fakeiface::g_screen);   // the screen object is `this` of the call, not the utility interface
    const char* path = "Saves\\single\\a.CivBeyondSwordSave";
    TK_CHECK(x.exiting_to_main_menu(path) == IfaceRefusal::None);
    TK_CHECK(g.exit_path == path);
}

// The popup entries (slots 16, 17 and 27 of the screen interface): each through the getter, with the screen object as `this`.
void test_the_popup_entries_go_through_the_screen_interface() {
    ExeInterface x = held(fakeiface::text_around());
    g.popup_up_value = true;
    g.popup_queued_value = true;
    bool up = false;
    bool queued = false;
    TK_CHECK(x.popup_up(&up) == IfaceRefusal::None && up);
    TK_CHECK(g.last_self == &fakeiface::g_screen);
    TK_CHECK(x.popup_queued(&queued) == IfaceRefusal::None && queued);
    TK_CHECK(x.clear_queued_popups() == IfaceRefusal::None);
    TK_CHECK(g.last_self == &fakeiface::g_screen);
    TK_CHECK_EQ(g.popup_up_calls, 1u);
    TK_CHECK_EQ(g.popup_queued_calls, 1u);
    TK_CHECK_EQ(g.clear_calls, 1u);
    TK_CHECK_EQ(g.getter_calls, 3u);
    TK_CHECK(!g.popup_queued_value);   // the clear emptied the queue; the modal popup (up) is not touched
    TK_CHECK(g.popup_up_value);
    TK_CHECK_EQ(kSlotIsPopupUp, 16u);
    TK_CHECK_EQ(kSlotIsPopupQueued, 17u);
    TK_CHECK_EQ(kSlotClearQueuedPopups, 27u);
    TK_CHECK(kSlotClearQueuedPopups < kInterfaceSlots);
}

void test_the_popup_entries_are_refused_like_every_call() {
    ExeInterface none;
    bool b = false;
    TK_CHECK(none.clear_queued_popups() == IfaceRefusal::NotCaptured);
    TK_CHECK(none.popup_up(&b) == IfaceRefusal::NotCaptured);
    ExeInterface x = held(fakeiface::text_around());
    fakeiface::g_screen_vt[kSlotClearQueuedPopups] = fakeiface::text_around().end;   // past `.text`
    TK_CHECK(x.clear_queued_popups() == IfaceRefusal::VtableOutsideText);
    TK_CHECK_EQ(g.clear_calls, 0u);
    fakeiface::g_screen_vt[kSlotIsPopupUp] = 0;
    TK_CHECK(x.popup_up(&b) == IfaceRefusal::VtableOutsideText);
    TK_CHECK_EQ(g.popup_up_calls, 0u);
    g.screen_null = true;
    TK_CHECK(x.popup_queued(&b) == IfaceRefusal::InterfaceNull);
}

void test_the_screen_interface_entry_is_checked_too() {
    ExeInterface x = held(fakeiface::text_around());
    fakeiface::g_screen_vt[kSlotExitingToMainMenu] = fakeiface::text_around().end;   // the first address past `.text`
    TK_CHECK(x.exiting_to_main_menu(nullptr) == IfaceRefusal::VtableOutsideText);
    TK_CHECK_EQ(g.getter_calls, 1u);   // the getter's own entry passed and it ran
    TK_CHECK_EQ(g.exit_calls, 0u);
}

void test_a_null_screen_interface_is_refused() {
    ExeInterface x = held(fakeiface::text_around());
    g.screen_null = true;
    TK_CHECK(x.exiting_to_main_menu(nullptr) == IfaceRefusal::InterfaceNull);
    TK_CHECK_EQ(g.exit_calls, 0u);
    TK_CHECK(strcmp(iface_word(IfaceRefusal::InterfaceNull), "interface-null") == 0);
}

// The slot numbers are the published header's declaration order (iface.h); a change is a deliberate edit of these lines.
void test_the_slot_numbers_are_the_counted_ones() {
    TK_CHECK_EQ(kSlotGetInterfaceIFace, 1u);
    TK_CHECK_EQ(kSlotIsGameActive, 26u);
    TK_CHECK_EQ(kSlotGetWorldBuilderMode, 38u);
    TK_CHECK_EQ(kSlotSetDone, 86u);
    TK_CHECK_EQ(kSlotQuickLoad, 151u);
    TK_CHECK_EQ(kSlotExitingToMainMenu, 115u);
    TK_CHECK(kSlotQuickLoad < kUtilitySlots);
    TK_CHECK(kSlotExitingToMainMenu < kInterfaceSlots);
    TK_CHECK(strcmp(kSetDllIfaceExport, "?setDLLIFace@CvGlobals@@QAEXPAVCvDLLUtilityIFaceBase@@@Z") == 0);
}

}  // namespace

int main() {
    TK_RUN(test_nothing_is_called_before_a_pointer_is_captured);
    TK_RUN(test_a_null_capture_releases_the_pointer);
    TK_RUN(test_nothing_is_called_while_the_text_is_unknown);
    TK_RUN(test_a_vtable_outside_the_text_is_refused_and_nothing_is_called);
    TK_RUN(test_the_text_range_is_inclusive_at_its_start_and_exclusive_at_its_end);
    TK_RUN(test_the_vtable_itself_must_lie_inside_the_exe_image);
    TK_RUN(test_a_slot_past_the_interface_s_count_is_refused);
    TK_RUN(test_a_zero_entry_or_a_null_vtable_is_refused);
    TK_RUN(test_the_getters_reach_their_slots_with_the_object_as_this);
    TK_RUN(test_set_done_and_quick_load_reach_their_slots);
    TK_RUN(test_exiting_to_main_menu_goes_through_the_screen_interface_with_the_path);
    TK_RUN(test_the_popup_entries_go_through_the_screen_interface);
    TK_RUN(test_the_popup_entries_are_refused_like_every_call);
    TK_RUN(test_the_screen_interface_entry_is_checked_too);
    TK_RUN(test_a_null_screen_interface_is_refused);
    TK_RUN(test_the_slot_numbers_are_the_counted_ones);
    return tk_finish();
}

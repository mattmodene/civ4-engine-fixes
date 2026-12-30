// modules/automation/core/iface.h
//
// Purpose: the exe's utility interface as the agent-automation module holds and calls it (CEF-005 item 10). The game DLL is
//          handed the exe's utility interface through its exported `CvGlobals::setDLLIFace`; the module interposes that export
//          through the loader (module.cpp) and keeps the pointer it is handed (`capture`). It is never searched for in memory.
//          Holding it is read-only: nothing here is called without a command (CEF-005 items 10 and 12, core/command.h), and a
//          command calls only the slots it needs (review M1: no command reads the game's state today).
//          Before EVERY call, through one snapshot of the held pointer (never re-read between the check and the call):
//            1. the slot must be below the interface's own count of virtual functions (`kUtilitySlots`, `kInterfaceSlots`);
//            2. the object's vtable pointer must be word-aligned, and the table's words up to and including the slot must lie
//               inside the exe's image (`set_exe`, found once from the exe's own headers through the loader's `host_info`),
//               so nothing is read through a vtable pointer that does not point into the exe [inferred: an interface the
//               exe implements has its vtable in the exe's own read-only data; S4 observes it];
//            3. the entry read from that slot must lie inside the exe's `.text` (vendor/loader/lib/fixkit/pe_text.h).
//          A call is refused otherwise, and a refusal is a word, never a fault. Each call is a thiscall through the SDK's
//          helper (`CIVML_THISCALL`, through vendor/loader/lib/fixkit/engine_call.h's `ThiscallFn`), never a hand-written calling sequence.
//          WHAT THE CHECKS CANNOT DO (review M1). They prove an entry is code of the exe, not that it is the right function:
//          a mis-numbered slot that lands on another function of the exe passes all three and is called with the wrong
//          signature. They do not make the object pointer itself safe either: it is read as the exe handed it, so a pointer
//          the exe freed without first handing over null would be read stale (review L1). The slot numbers are confirmed by
//          the interface-capture spike, S4, and by nothing here; until then every call through them is `[inferred]`, which
//          is why the module makes as few as it can (core/command.h).
//          The pointer is held in one aligned word written with release and read with acquire ordering (review L2): the
//          replacement of setDLLIFace runs on whichever thread the exe calls it from, and the tick on the loader's Python
//          thread (HOST-002 in civ4-mod-loader), which need not be the same thread.
//          No platform header, no allocation, no library call: restricted subset; tested natively with a fake interface.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_AUTOMATION_CORE_IFACE_H
#define CIV4CEF_AUTOMATION_CORE_IFACE_H

#include <stdint.h>

namespace civ4cef {
namespace automation {

// The decorated name of the game DLL's export the module interposes: `CvGlobals::setDLLIFace(CvDLLUtilityIFaceBase*)`, a
// public non-virtual thiscall member returning void. Every game DLL exports it and the exe delay-imports it by this name.
constexpr const char* kSetDllIfaceExport = "?setDLLIFace@CvGlobals@@QAEXPAVCvDLLUtilityIFaceBase@@@Z";

// Vtable slots, ALL `[inferred]` until the interface-capture spike S4 confirms them in the running exe. Counted in
// declaration order from the published game SDK headers every mod DLL compiles against (the utility interface, and the
// screen-interface object its getter returns; neither declares a virtual destructor). MSVC groups the overloads of one name,
// which reorders entries only inside that run (the utility interface's slots 13 to 18 and 21 to 23, the screen interface's
// 25 and 26); no slot below lies inside one. That the exe honours the order its game DLLs are built against is what S4
// closes; the original Beyond the Sword SDK's order is `[gap]` until then (CEF-005 Open Questions). A spike that finds a
// different slot changes the constant here and nothing else. The in-`.text` check above CANNOT catch a wrong number here
// (see "WHAT THE CHECKS CANNOT DO"); S4 is the only confirmation.
//
// The utility interface (CvDLLUtilityIFaceBase):
constexpr uint32_t kSlotGetInterfaceIFace = 1;    // the screen-interface object (CvDLLInterfaceIFaceBase*): `menu`
constexpr uint32_t kSlotIsGameActive = 26;        // bool isGameActive(): no caller today (review M1); kept for S4's revisit
constexpr uint32_t kSlotGetWorldBuilderMode = 38; // bool GetWorldBuilderMode(): likewise
constexpr uint32_t kSlotSetDone = 86;             // void SetDone(bool): `quit`
constexpr uint32_t kSlotQuickLoad = 151;          // void QuickLoad(): `load-quick`
constexpr uint32_t kUtilitySlots = 167;           // its virtual functions: a slot at or past this is refused
// The screen-interface object (CvDLLInterfaceIFaceBase):
constexpr uint32_t kSlotExitingToMainMenu = 115;  // void exitingToMainMenu(const char* szLoadFile = NULL): `menu`
// The popup entries of the same object, counted in declaration order from the published BTS SDK header `CvDLLInterfaceIFaceBase.h`
// (the BTS install's own SDK source, and Caveman2Cosmos's identical copy of that header): `isPopupUp` is declared at line 45,
// `isPopupQueued` at 46 and `clearQueuedPopups` at 58, which count to 0-based slots 16, 17 and 27 (the two `playGeneralSound`
// overloads at 25 and 26 are the only overload run before 27 and stay inside it, so 27 does not move). The same count puts
// `exitingToMainMenu` (header line 167) at 115, the slot S6 confirmed by effect, and gives 148 functions, the count above: the
// method is sound up to 115 and the total agrees. The slots themselves stay `[inferred]` until a run shows each by effect.
// `clearQueuedPopups` is a call the game DLL itself makes when the active player's turn ends (CvPlayer.cpp, in the BTS SDK
// source at line 9753 and in Caveman2Cosmos's at 12395: `gDLL->getInterfaceIFace()->clearQueuedPopups()`), so it is no decision.
constexpr uint32_t kSlotIsPopupUp = 16;           // bool isPopupUp(): a popup is on screen
constexpr uint32_t kSlotIsPopupQueued = 17;       // bool isPopupQueued(): a popup waits in the queue
constexpr uint32_t kSlotClearQueuedPopups = 27;   // void clearQueuedPopups(): drops the queued popups, answers none
constexpr uint32_t kInterfaceSlots = 148;         // its virtual functions

// A range of addresses: [begin, end). Empty (begin >= end) means unknown, never "everything".
struct AddressRange {
    uintptr_t begin;
    uintptr_t end;
};

// Why a call through the interface was not made. The words are the log vocabulary (`iface_word`).
enum class IfaceRefusal : uint8_t {
    None = 0,
    NotCaptured,         // no pointer was handed to setDLLIFace yet (or a null one was): spike S4's "S4-late" outcome
    TextUnknown,         // the exe's image or `.text` was not found at start, so no vtable or entry can be checked
    VtableOutsideText,   // the entry to be called lies outside the exe's `.text`
    InterfaceNull,       // the utility interface returned no screen-interface object
    VtableOutsideImage,  // the object's vtable pointer is unaligned, or its words up to the slot lie outside the exe's image
    SlotOutOfRange,      // the slot is at or past the interface's count of virtual functions
};
const char* iface_word(IfaceRefusal r);

class ExeInterface {
public:
    constexpr ExeInterface() : image_{0, 0}, text_{0, 0}, utility_(0), captures_(0) {}

    // Forgets everything: a module starts clean each time it initialises.
    void reset() { *this = ExeInterface(); }

    // The exe's image and its `.text`, found once at start (an empty range means unknown; either unknown refuses every call).
    void set_exe(AddressRange image, AddressRange text) {
        image_ = image;
        text_ = text;
    }
    AddressRange image() const { return image_; }
    AddressRange text() const { return text_; }
    bool known() const { return image_.begin < image_.end && text_.begin < text_.end; }

    // The pointer the exe handed to setDLLIFace (null releases it). Holding it calls nothing.
    void capture(void* utility) {
        __atomic_store_n(&utility_, reinterpret_cast<uintptr_t>(utility), __ATOMIC_RELEASE);
        captures_ += utility != nullptr ? 1u : 0u;
    }
    void* utility() const { return reinterpret_cast<void*>(__atomic_load_n(&utility_, __ATOMIC_ACQUIRE)); }
    bool captured() const { return utility() != nullptr; }
    uint32_t captures() const { return captures_; }

    // True when `address` lies inside the exe's `.text`.
    bool in_text(uintptr_t address) const { return text_.begin < text_.end && address >= text_.begin && address < text_.end; }
    // True when the `length` bytes at `address` lie inside the exe's image (no wrap).
    bool in_image(uintptr_t address, uintptr_t length) const {
        return image_.begin < image_.end && address >= image_.begin && address < image_.end && length <= image_.end - address;
    }

    // The entry at `slot` of the vtable of `object` (an interface of `slots` virtual functions), in `*out`, refused unless
    // the three checks above pass. Reads the object's first word (its vtable) and, only once that is checked, the entry;
    // calls nothing. `*out` is written only on None.
    IfaceRefusal entry(const void* object, uint32_t slot, uint32_t slots, uintptr_t* out) const;

    // The calls. Each takes one snapshot of the held pointer, checks its entry, and calls through that same snapshot.
    IfaceRefusal is_game_active(bool* out) const;       // no caller in the module today (review M1)
    IfaceRefusal world_builder_mode(bool* out) const;   // no caller in the module today (review M1)
    IfaceRefusal set_done(bool done) const;
    IfaceRefusal quick_load() const;
    // exitingToMainMenu(`load_file`) on the screen-interface object the utility interface's getter returns; `load_file` null
    // is a plain return to the menu. Both entries (the getter's and the call's) are checked.
    IfaceRefusal exiting_to_main_menu(const char* load_file) const;
    // The popup entries of the screen-interface object (slots above), each with both entries checked like `exiting_to_main_menu`.
    // `clear_queued_popups` drops the queue and answers no popup; `popup_up` and `popup_queued` only read.
    IfaceRefusal clear_queued_popups() const;
    IfaceRefusal popup_up(bool* out) const;
    IfaceRefusal popup_queued(bool* out) const;

private:
    // The screen-interface object and one of its entries: the utility interface's getter (checked), its result (not null), then
    // `slot` of that object (checked against `kInterfaceSlots`). `*screen` and `*fn` are written only on None.
    IfaceRefusal screen_entry(uint32_t slot, void** screen, uintptr_t* fn) const;
    // The snapshot's own refusal (not captured, unknown exe), or None with `*self` set.
    IfaceRefusal ready(void** self) const;

    AddressRange image_;
    AddressRange text_;
    uintptr_t    utility_;    // the held pointer, as a word: only through __atomic loads and stores
    uint32_t     captures_;
};

}  // namespace automation
}  // namespace civ4cef

#endif  // CIV4CEF_AUTOMATION_CORE_IFACE_H

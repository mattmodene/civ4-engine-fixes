// tests/loader-hosted/test_automation.cpp
//
// Purpose: the agent-automation module (modules/automation/) run THROUGH THE LOADER'S OWN MODULE HOST (civ4-mod-loader
//          core/modhost.cpp, core/pybridge.cpp), over the small fake Python of fake_python.h: the module's real exports are
//          handed to the host as the shell hands it a loaded DLL, the loader's real `tick_register`, tick delivery,
//          session gate and `python_call` run, and only Python itself is faked. What is proved: the tick reaches the module
//          only once the bridge is published and then flows to `AgentRepl.onMenuTick` through the loader's real session gate
//          and `python_call`, by name and with the import flag (the fake records the names and which of the two bridge
//          functions ran); a network or play-by-email game, or a game that cannot answer, never gets a Python call (the
//          loader's gate verdict is inert and the module says so once); a console that raises is one log line and the
//          module keeps running; a module switched off in its section is never initialised; an enabled module with every
//          feature off registers no tick at all. The interface capture and channel P (CEF-005 items 10 to 12) run through the
//          host too: the module's descriptor (target both) is read back and accepted, module_init's `interpose` of the game
//          DLL's `setDLLIFace` export is armed at the mod DLL's mapping and settles on the exe's delay-import slot, the exe's
//          call through that slot reaches the module's replacement, which keeps the pointer and forwards to the export; a
//          command AgentRepl hands over then calls an interface entry inside the synthetic exe's `.text` in single player, and
//          is refused, calling nothing, for an interface whose vtable lies outside it and in hotseat.
//          Built only by `make test-loader-hosted` (mk/loader-hosted.mk), as its own binary: module exports have one set of
//          names per binary.
// Authors: Matt Modene (@mattmodene)

#include <stdio.h>
#include <string.h>
#include <sys/mman.h>

#include "fake_python.h"
#include "host_fixture.h"
#include "modules/automation/core/iface.h"

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);

namespace {

using namespace civ4ml;
using namespace hostfx;

constexpr uint32_t kFirstTick = 100000;   // a clock value well past any start-up interval
constexpr uint32_t kStep = 300;           // more than the 250 ms a tick is paced at (CIVML_TICK_HZ 4)

struct Case {
    const char* section = "[automation]\nenabled=true\n";   // the module's own section of civ4ml.ini
    long        session = 1;       // what the fake game answers to session_kind(): 1 single, 2 network, 3 hotseat, 4 PBEM
    bool        publish = true;    // the exe's DLLPublishToPython returned (the bridge is published)
};

Host* start(const Case& c) {
    Host* h = fresh_host(parse_config(c.section));
    reset_fakes();
    fakepy::reset();
    fakepy::g_py.session = c.session;
    h->env.python_lookup = fakepy::lookup;
    h->mod.present = true;
    strncpy(h->mod.path, "Assets\\CvGameCoreDLL.dll", sizeof h->mod.path - 1);
    HostModuleExports e = {module_describe, module_init, module_on_phase, module_shutdown};
    TK_CHECK(host_add_module(h, e, "automation.dll") == CIVML_OK);
    host_start(h);
    if (c.publish) {
        TK_CHECK(host_python_returned(h));
    }
    return h;
}

// The menu entry's calls alone (the module also calls AgentRepl.automationNext after each one that reached the console).
unsigned menu_calls() {
    return fakepy::g_py.pycalls - fakepy::g_py.next_calls;
}

// `n` ticks, each past the pacing interval of the one before.
void tick(Host* h, unsigned n, uint32_t first = kFirstTick) {
    for (unsigned i = 0; i < n; ++i) {
        host_tick(h, first + i * kStep, true);
    }
}

void test_a_tick_reaches_the_console_through_the_real_gate_and_python_call() {
    Host* h = start(Case());
    TK_CHECK_EQ(host_running(h), 1u);
    TK_CHECK(log_has("automation: menu pump on"));
    tick(h, 3);
    TK_CHECK_EQ(fakepy::g_py.session_calls, 3u);   // the gate is read on every tick before every call, never kept
    TK_CHECK_EQ(menu_calls(), 3u);
    TK_CHECK_EQ(fakepy::g_py.pycalls_cold, 3u);    // the import flag: the loader ran the bridge's `call_cold`
    TK_CHECK_EQ(fakepy::g_py.next_calls, 3u);      // and channel P's poll after each, without it (call_loaded)
    TK_CHECK(strcmp(fakepy::g_py.py_module, "AgentRepl") == 0);
    TK_CHECK(strcmp(fakepy::g_py.py_function, "automationNext") == 0);   // the last call of the tick: channel P's poll
    TK_CHECK(log_has("menu-pump answered calls=1"));
    TK_CHECK(!log_has("automation: command="));    // automationNext answered 0: no action
    TK_CHECK_EQ(log_count("menu-pump answered"), 1u);
    TK_CHECK_EQ(host_running(h), 1u);
}

// Review H1: the menu answers single player, then a network game starts. The loader's verdict for the module changes only when the
// module asks, so a pump that kept "active" would still get its calls through. This one reads the gate again each tick.
void test_a_menu_that_turns_into_a_network_game_gets_no_further_python_call() {
    Host* h = start(Case());
    tick(h, 2);
    TK_CHECK_EQ(menu_calls(), 2u);
    const unsigned before = fakepy::g_py.pycalls;
    fakepy::g_py.session = 2;                  // a network game is now in progress
    tick(h, 6, kFirstTick + 100000);           // far on, so every tick is due whatever the retry delay is
    TK_CHECK_EQ(fakepy::g_py.pycalls, before); // not one more call reached Python
    TK_CHECK(log_has("menu-pump refused reason=gate-inert kind=2"));
    fakepy::g_py.session = 1;                  // back to a single-player game or the menu
    tick(h, 3, kFirstTick + 10000000);
    TK_CHECK(fakepy::g_py.pycalls > before);
    TK_CHECK_EQ(host_running(h), 1u);
}

void test_no_tick_is_delivered_before_the_bridge_is_published() {
    Case c;
    c.publish = false;
    Host* h = start(c);
    tick(h, 4);
    TK_CHECK_EQ(fakepy::g_py.pycalls, 0u);
    TK_CHECK_EQ(fakepy::g_py.session_calls, 0u);
    TK_CHECK(host_python_returned(h));
    tick(h, 2);
    TK_CHECK_EQ(menu_calls(), 2u);   // and then it flows
}

void test_a_tick_that_did_not_come_from_the_exe_text_is_never_delivered() {
    Host* h = start(Case());
    host_tick(h, kFirstTick, false);
    TK_CHECK_EQ(fakepy::g_py.pycalls, 0u);
}

void test_a_network_game_never_gets_a_python_call() {
    Case c;
    c.session = 2;
    Host* h = start(c);
    tick(h, 6);
    TK_CHECK_EQ(fakepy::g_py.pycalls, 0u);   // the loader's verdict is inert and the module asked for nothing more
    TK_CHECK(log_has("reason=gate-inert"));
    TK_CHECK_EQ(log_count("reason=gate-inert"), 1u);
    TK_CHECK_EQ(host_running(h), 1u);
}

void test_a_play_by_email_game_never_gets_a_python_call() {
    Case c;
    c.session = 4;
    Host* h = start(c);
    tick(h, 4);
    TK_CHECK_EQ(fakepy::g_py.pycalls, 0u);
}

void test_a_game_that_cannot_answer_never_gets_a_python_call() {
    Case c;
    c.session = 9;   // outside 1..4: a bad result, the kind is unknown and the verdict inert without multiplayer=on
    Host* h = start(c);
    tick(h, 4);
    TK_CHECK_EQ(fakepy::g_py.pycalls, 0u);
    TK_CHECK(log_has("kind=unknown"));                                   // the loader's own line
    TK_CHECK(log_has("menu-pump refused reason=gate-unknown kind=0"));   // the module's: the menu question, in one line
}

// AUT-001: `multiplayer=on` makes the loader's verdict active for a network, PBEM or unknown session (state=none modules), and
// must never lift the module's own refusal by kind.
void test_multiplayer_on_never_lifts_the_refusal_for_a_network_pbem_or_unknown_game() {
    const long sessions[] = {2, 4, 9};   // network, PBEM, a bad result (unknown)
    for (long s : sessions) {
        Case c;
        c.section = "[automation]\nenabled=true\nmultiplayer=on\n";
        c.session = s;
        Host* h = start(c);
        tick(h, 6);
        TK_CHECK(log_has("verdict=active"));                       // the loader did let it through
        TK_CHECK_EQ(fakepy::g_py.pycalls, 0u);                     // and the module made no python_call
        TK_CHECK(log_has("menu-pump refused reason=gate-kind kind="));
        TK_CHECK_EQ(host_running(h), 1u);
    }
}

void test_hotseat_counts_as_single_player() {
    Case c;
    c.session = 3;
    Host* h = start(c);
    tick(h, 2);
    TK_CHECK_EQ(menu_calls(), 2u);
    (void)h;
}

void test_a_console_that_raises_is_one_line_and_the_module_keeps_running() {
    Host* h = start(Case());
    fakepy::g_py.pycall_raise = true;
    tick(h, 8);
    TK_CHECK_EQ(log_count("menu-pump refused reason=console-raised"), 1u);
    TK_CHECK_EQ(host_running(h), 1u);   // a refused call never disables the module and never ends the process
    fakepy::g_py.pycall_raise = false;
    tick(h, 12, kFirstTick + 100000);   // the delay has grown; far enough on, it is retried and answers
    TK_CHECK(log_has("menu-pump answered"));
}

// Owner decision 2026-12-08: the module has no options, so an enabled module runs its built features, and a section with
// nothing but the loader's own `enabled` key is enough to start the menu pump through the host's real tick registration.
void test_an_enabled_module_with_no_other_key_starts_the_menu_pump() {
    Case c;
    c.section = "[automation]\nenabled=true\n";
    Host* h = start(c);
    TK_CHECK(log_has("automation: menu pump on"));
    TK_CHECK(!log_has("all features off"));
    tick(h, 4);
    TK_CHECK(fakepy::g_py.pycalls > 0u);
    TK_CHECK(h->tick_any != 0u);
}

// A module with no section at all is read as enabled (HOST-004 item 4), so it starts the same way.
void test_a_module_with_no_section_is_enabled_and_starts_the_menu_pump() {
    Case c;
    c.section = "";
    Host* h = start(c);
    TK_CHECK(log_has("automation: menu pump on"));
    tick(h, 4);
    TK_CHECK(fakepy::g_py.pycalls > 0u);
}

void test_a_module_switched_off_in_its_section_is_never_initialised() {
    Case c;
    c.section = "[automation]\nenabled=false\n";
    Host* h = start(c);
    TK_CHECK(!log_has("automation:"));
    TK_CHECK(!log_has("menu pump"));
    tick(h, 4);
    TK_CHECK_EQ(fakepy::g_py.pycalls, 0u);
    TK_CHECK_EQ(h->tick_any, 0u);
}

// ---- the interface capture and channel P (CEF-005 items 10 to 12) through the host

constexpr const char* kPad = "PadA";
const char* const kCaptureDelay[2] = {civ4cef::automation::kSetDllIfaceExport, kPad};   // the exe's delay imports
// The game DLL's exports, sorted ('?' < 'D' < 'P'): setDLLIFace (function 0), the Python publisher the host's python-ready
// trigger needs a module with `python-ready` to find (function 1, never called here), and the pad.
const char* const kCaptureExports[3] = {civ4cef::automation::kSetDllIfaceExport, "DLLPublishToPython", kPad};

// Synthetic code in the synthetic exe's `.text` (host x86-64, the test's own bytes): the entries of a fake utility interface.
constexpr uint32_t kStubDone = 0x11C0;    // SetDone: movabs rax, &g_done_flag; mov byte [rax], 1; ret
constexpr uint32_t kStubFalse = 0x11E0;   // isGameActive and GetWorldBuilderMode: xor eax, eax; ret
volatile uint8_t g_done_flag = 0;

// The fake interface's vtable lies inside the synthetic exe's image, in its `.data` (0x3000..0x4000, which nothing else of
// the exe uses here), as the real one lies in the exe's own data: the module checks the table's words against the image
// (review L1) before it reads an entry.
constexpr uint32_t kVtableRva = 0x3400;
static_assert(kVtableRva + civ4cef::automation::kUtilitySlots * sizeof(uintptr_t) <= pebuild::kImageSize, "vtable fits");
uintptr_t* g_vtable = nullptr;   // set by start_with_capture, into the arena
uintptr_t g_vtable_outside[civ4cef::automation::kUtilitySlots];   // the test binary's own data: outside every image
struct FakeUtility {
    const uintptr_t* vtable;
};
FakeUtility g_utility = {nullptr};

uintptr_t* capture_slot() {
    return reinterpret_cast<uintptr_t*>(&g_arena->exe.bytes[pebuild::kDelayIatRva]);
}

// A host whose exe delay-imports setDLLIFace and whose game DLL exports it (a bare `ret`), the module added and started, the
// game DLL mapped (gamedll-mapped arms the interposition), the exe's slot resolved to the export and a safe point (the
// compare-and-swap puts the module's replacement in it), and the bridge published.
Host* start_with_capture(const Case& c) {
    Host* h = fresh_host(parse_config(c.section));
    reset_fakes();
    fakepy::reset();
    fakepy::g_py.session = c.session;
    h->env.python_lookup = fakepy::lookup;
    pebuild::set_delay_imports(&g_arena->exe, "CvGameCoreDLL.dll", kCaptureDelay, 2);
    pebuild::set_exports_wide(&g_arena->mod, kCaptureExports, 3, 0x40);
    *capture_slot() = reinterpret_cast<uintptr_t>(&g_arena->exe.bytes[kThunkRva]);   // the exe's binding thunk
    TK_CHECK_EQ(mprotect(g_arena, sizeof(Arena), PROT_READ | PROT_WRITE | PROT_EXEC), 0);
    g_arena->mod.bytes[0x1000] = 0xC3;   // the export: ret
    const uint8_t done[14] = {0x48, 0xB8, 0, 0, 0, 0, 0, 0, 0, 0, 0xC6, 0x00, 0x01, 0xC3};
    memcpy(&g_arena->exe.bytes[kStubDone], done, sizeof done);
    const uintptr_t flag = reinterpret_cast<uintptr_t>(&g_done_flag);
    memcpy(&g_arena->exe.bytes[kStubDone + 2], &flag, sizeof flag);
    const uint8_t no[3] = {0x31, 0xC0, 0xC3};
    memcpy(&g_arena->exe.bytes[kStubFalse], no, sizeof no);
    g_done_flag = 0;
    g_vtable = reinterpret_cast<uintptr_t*>(&g_arena->exe.bytes[kVtableRva]);
    memset(g_vtable, 0, civ4cef::automation::kUtilitySlots * sizeof(uintptr_t));
    g_utility.vtable = g_vtable;
    HostModuleExports e = {module_describe, module_init, module_on_phase, module_shutdown};
    TK_CHECK(host_add_module(h, e, "automation.dll") == CIVML_OK);
    host_start(h);
    host_mod_loaded(h, mod_span(), true, nullptr, CIVML_LOCK_HELD_BY_SELF);
    host_library_loaded(h, mod_span(), true, nullptr, 0, false);
    *capture_slot() = mod_export(0);   // the exe's delay helper resolved the export
    host_safe_point(h);
    TK_CHECK(host_python_returned(h));
    return h;
}

// The exe's own call through its slot: CvGlobals::setDLLIFace(utility).
void exe_sets_the_interface(void* utility) {
    using Fn = void (*)(void*, void*);   // thiscall is the plain convention on the 64-bit test host
    int globals = 0;
    reinterpret_cast<Fn>(*capture_slot())(&globals, utility);
}

void inside_text_vtable() {
    using namespace civ4cef::automation;
    g_vtable[kSlotSetDone] = reinterpret_cast<uintptr_t>(&g_arena->exe.bytes[kStubDone]);
    g_vtable[kSlotIsGameActive] = reinterpret_cast<uintptr_t>(&g_arena->exe.bytes[kStubFalse]);
    g_vtable[kSlotGetWorldBuilderMode] = reinterpret_cast<uintptr_t>(&g_arena->exe.bytes[kStubFalse]);
}

void test_the_descriptor_is_accepted_and_the_set_dll_iface_interposition_settles_on_the_exe_slot() {
    Host* h = start_with_capture(Case());
    if (host_running(h) != 1u) {
        fprintf(stderr, "  log:\n%s", g_log);   // the host's own account of why not
    }
    TK_CHECK_EQ(host_running(h), 1u);
    const CivmlModule* m = host_module(h, "automation");
    TK_CHECK(m != nullptr && m->state == HostModState::Running);
    TK_CHECK(m->target_kind == CIVML_TARGET_BOTH);
    TK_CHECK(!log_has("held reason="));                         // not an adapter: started at once, before the game DLL
    TK_CHECK(log_has("automation: interface capture on"));
    TK_CHECK(log_has("interposing export=?setDLLIFace@CvGlobals@@QAEXPAVCvDLLUtilityIFaceBase@@@Z"));
    TK_CHECK(log_has("applied plan=mod-dll"));
    TK_CHECK(*capture_slot() != mod_export(0));                 // the replacement is in the slot now
    TK_CHECK_EQ(log_count("module=automation disabled"), 0u);
    exe_sets_the_interface(&g_utility);
    TK_CHECK(log_has("automation: interface captured"));
    TK_CHECK_EQ(host_running(h), 1u);
}

void test_a_handed_over_quit_calls_set_done_through_an_entry_inside_the_exe_text() {
    Host* h = start_with_capture(Case());
    inside_text_vtable();
    exe_sets_the_interface(&g_utility);
    fakepy::g_py.next_result = 2;   // AgentRepl hands `quit` over
    tick(h, 1);
    TK_CHECK_EQ(fakepy::g_py.next_calls, 1u);
    TK_CHECK(log_has("automation: accepted command=quit seq=1"));   // written before the call (review M1b)
    TK_CHECK(log_has("automation: command=quit seq=1 result=called"));
    TK_CHECK(!log_has("automation: state"));                        // the state is not read (review M1)
    TK_CHECK_EQ(g_done_flag, 1u);
    TK_CHECK_EQ(host_running(h), 1u);   // SetDone asks the game to finish; the module itself ends nothing
}

void test_a_command_through_a_vtable_outside_the_exe_text_is_refused() {
    Host* h = start_with_capture(Case());
    // The entries point into the game DLL's image, not the exe's `.text` (the vtable check is against the exe's own headers).
    g_vtable[civ4cef::automation::kSlotSetDone] = mod_export(0);
    exe_sets_the_interface(&g_utility);
    fakepy::g_py.next_result = 2;
    tick(h, 1);
    TK_CHECK(log_has("automation: command=quit seq=1 result=vtable-outside-text"));
    TK_CHECK_EQ(g_done_flag, 0u);
}

// Review L1: a vtable outside the exe's image (here, the test binary's own data) is refused before an entry is read.
void test_a_command_through_a_vtable_outside_the_exe_image_is_refused() {
    Host* h = start_with_capture(Case());
    memcpy(g_vtable_outside, g_vtable, sizeof g_vtable_outside);
    g_vtable_outside[civ4cef::automation::kSlotSetDone] = reinterpret_cast<uintptr_t>(&g_arena->exe.bytes[kStubDone]);
    g_utility.vtable = g_vtable_outside;
    exe_sets_the_interface(&g_utility);
    fakepy::g_py.next_result = 2;
    tick(h, 1);
    TK_CHECK(log_has("automation: command=quit seq=1 result=vtable-outside-image"));
    TK_CHECK_EQ(g_done_flag, 0u);
}

void test_a_command_before_the_interface_is_captured_is_refused() {
    Host* h = start_with_capture(Case());
    fakepy::g_py.next_result = 1;
    tick(h, 1);
    TK_CHECK(log_has("automation: command=menu seq=1 result=interface-not-captured"));
}

void test_a_command_in_hotseat_is_refused_by_kind_and_calls_nothing() {
    Case c;
    c.session = 3;
    Host* h = start_with_capture(c);
    inside_text_vtable();
    exe_sets_the_interface(&g_utility);
    fakepy::g_py.next_result = 2;
    tick(h, 1);
    TK_CHECK(log_has("menu-pump answered"));                   // the pump runs in hotseat
    TK_CHECK(log_has("automation: command=quit seq=1 result=gate-kind kind=3"));
    TK_CHECK_EQ(g_done_flag, 0u);
    TK_CHECK(!log_has("automation: accepted"));   // refused, never confirmed as received (review L5)
}

// AUT-001: `multiplayer=on` never lifts the commands' refusal either; a network game's pump is refused, so nothing is polled.
void test_multiplayer_on_never_polls_for_a_command_in_a_network_game() {
    Case c;
    c.section = "[automation]\nenabled=true\nmultiplayer=on\n";
    c.session = 2;
    Host* h = start_with_capture(c);
    inside_text_vtable();
    exe_sets_the_interface(&g_utility);
    fakepy::g_py.next_result = 2;
    tick(h, 4);
    TK_CHECK_EQ(fakepy::g_py.next_calls, 0u);
    TK_CHECK_EQ(g_done_flag, 0u);
}

// The direct-fill commands (codes 5 and 6, core/direct_fill.h) through the host's real phases, tick and `site_verify`, with the
// module's REAL table (the GOG windows): the synthetic exe holds no game bytes, so no window can match it. The module scans the
// synthetic `.text` from its code-ready phase handler, where the loader answers (every candidate a real miss, none refused), finds
// nothing, and the command then refuses `window-missing` after its `accepted` line, calls nothing, and keeps running (a refusal
// never disables it). The first build scanned from the tick instead, where the loader refuses every call (CIVML_ERR_PHASE): that
// read as `matches=0` here too, which is why this test could not see the defect; the `refused=` field now tells the two apart,
// and tests/loader-hosted/test_automation_fill.cpp proves a planted window is found.
void test_a_fill_command_after_a_code_ready_scan_through_the_real_site_verify_refuses_window_missing() {
    Host* h = start_with_capture(Case());
    TK_CHECK(log_has("automation: window name=automation-fill-light not-located by=scan matches=0 stride=16 asked="));
    TK_CHECK(!log_has("refused="));   // the loader answered every candidate: real misses
    inside_text_vtable();
    exe_sets_the_interface(&g_utility);
    fakepy::g_py.next_result = 5;   // AgentRepl hands `fill-light` over
    tick(h, 1);
    if (!log_has("automation: command=fill-light seq=1 result=window-missing")) {
        fprintf(stderr, "  log:\n%s", g_log);
    }
    TK_CHECK(log_has("automation: accepted command=fill-light seq=1"));
    TK_CHECK_EQ(log_count("automation: window name=automation-fill-light not-located"), 1u);   // not located again from the tick
    TK_CHECK(log_has("automation: command=fill-light seq=1 result=window-missing"));
    TK_CHECK_EQ(log_count("module=automation disabled"), 0u);
    TK_CHECK_EQ(host_running(h), 1u);
    fakepy::g_py.next_result = 6;   // and `fill-rebuild`, refused the same way, at a later tick
    tick(h, 1, kFirstTick + 4 * kStep);
    TK_CHECK(log_has("automation: command=fill-rebuild seq=2 result=window-missing"));
    TK_CHECK_EQ(g_done_flag, 0u);   // no interface entry was called either
}

// Codes 7 and 8 over the loader's real tick, session gate and python_call: the module calls the console's own entry by name (the fake
// answers `pycall_result`), logs the count, and touches no interface entry.
void test_the_python_commands_call_the_consoles_entries_by_name_through_the_real_python_call() {
    Host* h = start_with_capture(Case());
    inside_text_vtable();
    exe_sets_the_interface(&g_utility);
    fakepy::g_py.pycall_result = 1;
    fakepy::g_py.next_result = 7;
    tick(h, 1);
    TK_CHECK(log_has("automation: accepted command=dismiss-popups seq=1"));
    // this fake interface has no screen-interface getter (slot 1 is empty), so the engine's popup entries are refused with the
    // interface's word and the console's two calls still run: its count is the one `automationDismissPopups` answered
    TK_CHECK(log_has("automation: command=dismiss-popups seq=1 result=called closed=1 cleared=0 left=unknown native=vtable-outside-text"));
    TK_CHECK(strcmp(fakepy::g_py.py_module, "AgentRepl") == 0);
    TK_CHECK(strcmp(fakepy::g_py.py_function, "automationScreensLeft") == 0);   // the last console call of the command
    fakepy::g_py.pycall_result = 52416;
    fakepy::g_py.next_result = 8;
    tick(h, 1, kFirstTick + 4 * kStep);
    TK_CHECK(log_has("automation: command=reveal-map seq=2 result=called count=52416"));
    TK_CHECK(strcmp(fakepy::g_py.py_function, "automationRevealMap") == 0);
    fakepy::g_py.pycall_result = -1;
    fakepy::g_py.next_result = 7;
    tick(h, 1, kFirstTick + 8 * kStep);
    TK_CHECK(log_has("automation: command=dismiss-popups seq=3 result=python-error"));
    TK_CHECK_EQ(g_done_flag, 0u);
    TK_CHECK_EQ(log_count("module=automation disabled"), 0u);
    TK_CHECK_EQ(host_running(h), 1u);
}

void test_a_fill_command_in_hotseat_is_refused_by_kind_and_calls_nothing() {
    Case c;
    c.session = 3;
    Host* h = start_with_capture(c);
    fakepy::g_py.next_result = 6;
    tick(h, 1);
    TK_CHECK(log_has("automation: command=fill-rebuild seq=1 result=gate-kind kind=3"));
    TK_CHECK(!log_has("automation: accepted"));
    TK_CHECK_EQ(log_count("automation: window name=automation-fill-rebuild"), 1u);   // the code-ready locate only
}

}  // namespace

int main() {
    TK_RUN(test_a_tick_reaches_the_console_through_the_real_gate_and_python_call);
    TK_RUN(test_a_menu_that_turns_into_a_network_game_gets_no_further_python_call);
    TK_RUN(test_no_tick_is_delivered_before_the_bridge_is_published);
    TK_RUN(test_a_tick_that_did_not_come_from_the_exe_text_is_never_delivered);
    TK_RUN(test_a_network_game_never_gets_a_python_call);
    TK_RUN(test_a_play_by_email_game_never_gets_a_python_call);
    TK_RUN(test_a_game_that_cannot_answer_never_gets_a_python_call);
    TK_RUN(test_multiplayer_on_never_lifts_the_refusal_for_a_network_pbem_or_unknown_game);
    TK_RUN(test_hotseat_counts_as_single_player);
    TK_RUN(test_a_console_that_raises_is_one_line_and_the_module_keeps_running);
    TK_RUN(test_an_enabled_module_with_no_other_key_starts_the_menu_pump);
    TK_RUN(test_a_module_with_no_section_is_enabled_and_starts_the_menu_pump);
    TK_RUN(test_a_module_switched_off_in_its_section_is_never_initialised);
    TK_RUN(test_the_descriptor_is_accepted_and_the_set_dll_iface_interposition_settles_on_the_exe_slot);
    TK_RUN(test_a_handed_over_quit_calls_set_done_through_an_entry_inside_the_exe_text);
    TK_RUN(test_a_command_through_a_vtable_outside_the_exe_text_is_refused);
    TK_RUN(test_a_command_through_a_vtable_outside_the_exe_image_is_refused);
    TK_RUN(test_a_command_before_the_interface_is_captured_is_refused);
    TK_RUN(test_a_command_in_hotseat_is_refused_by_kind_and_calls_nothing);
    TK_RUN(test_multiplayer_on_never_polls_for_a_command_in_a_network_game);
    TK_RUN(test_a_fill_command_after_a_code_ready_scan_through_the_real_site_verify_refuses_window_missing);
    TK_RUN(test_the_python_commands_call_the_consoles_entries_by_name_through_the_real_python_call);
    TK_RUN(test_a_fill_command_in_hotseat_is_refused_by_kind_and_calls_nothing);
    return tk_finish();
}

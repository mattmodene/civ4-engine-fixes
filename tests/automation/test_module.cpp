// tests/automation/test_module.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the agent-automation module's entry points
//          (modules/automation/module.cpp) against a fake loader: the descriptor and its inertness (describing makes no
//          loader call and the module is mapped and described without being initialised), that an enabled module reads NO
//          option (the module declares none, owner decision 2026-12-08: loaded and enabled means every built feature runs, so
//          even a host that holds the old switch keys is never asked for them), the menu pump's registration (`tick_register`
//          with flags 0) and the flow from the registered tick through the session gate to `python_call` with the console's
//          two names, the all-or-nothing disable of a refused registration, and a
//          refused call (one line, no disable, no end); the interface capture (CEF-005 item 10: one `interpose` of the game
//          DLL's `setDLLIFace` export from module_init, the replacement keeping the pointer and forwarding to the export, a
//          refused registration leaving the pump running), the exe's `.text` read from a fake exe image's own headers, and
//          channel P after each pump call that reached the console (a command against an interface whose vtable lies outside
//          that `.text` is refused and nothing is called). That the module has no exit path is `make check-automation-no-exit`.
// Authors: Matt Modene (@mattmodene)

#include <stddef.h>
#include <string.h>
#include <sys/mman.h>

#include "fake_iface.h"
#include "vendor/loader/lib/fixkit/engine_call.h"

#include "modules/automation/core/direct_fill.h"
#include "modules/automation/marker.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "vendor/loader/sdk/civml_sdk.h"
#include "vendor/loader/tests/native/testkit.h"

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);

CIV4CEF_AUTOMATION_MARKER_DECLARE;

namespace {

struct Host {
    // what the test makes the loader answer
    const char* options[8][2] = {};   // key, value (null key ends the list): the old switch keys, which the module must never ask for
    uint32_t    option_calls = 0;
    CivmlStatus tick_status = CIVML_OK;
    uint32_t    gate_verdict = CIVML_GATE_ACTIVE;
    uint32_t    gate_kind = CIVML_SESSION_SINGLE;
    CivmlStatus call_status = CIVML_OK;
    int32_t     next_code = 0;              // what AgentRepl.automationNext answers
    CivmlStatus interpose_status = CIVML_OK;
    CivmlStatus map_watch_status = CIVML_OK;   // the answer of map_watch
    CivmlMapState map_state = {};              // what map_state answers (watch ON unless a test says otherwise)
    const void* exe_base = nullptr;         // host_info's exe image (null: host_info fails)
    uint32_t    exe_size = 0;
    const char* label = "";                 // host_info's exe build label
    // what the module did
    uint32_t    site_calls = 0;             // site_verify calls (every one a miss: no window matches the fake exe)
    uint32_t    site_first_rva = 0xFFFFFFFFu;
    uint32_t    site_min_rva = 0xFFFFFFFFu;
    uint32_t    site_max_end = 0;           // the largest rva + length asked
    uint32_t    site_misaligned = 0;        // asked at an rva that is not a multiple of 16
    uint32_t    site_bad = 0;               // a site that is not an exe window at offset 0
    bool        in_phase = false;           // inside a phase delivery: site_verify answers only then (else CIVML_ERR_PHASE)
    uint32_t    site_refused = 0;           // site_verify calls made outside one
    uint32_t    total_calls = 0;
    uint32_t    log_count = 0;
    uint32_t    last_level = 0;
    char        lines[16][176] = {};
    uint32_t    levels[16] = {};
    uint32_t    tick_registers = 0;
    CivmlTickFn tick_fn = nullptr;
    uint32_t    tick_flags = 0xFFFFFFFFu;
    uint32_t    gate_calls = 0;
    uint32_t    python_calls = 0;
    char        py_module[80] = {};
    char        py_function[80] = {};
    uint32_t    py_flags = 0xFFFFFFFFu;
    uint32_t    next_calls = 0;
    uint32_t    interposes = 0;
    char        interpose_name[96] = {};
    void*       interpose_replacement = nullptr;
    void**      interpose_original = nullptr;
    uint32_t    disable_calls = 0;
    char        disable_reason[64] = {};
    uint32_t    map_watches = 0;
    uint32_t    map_watch_flags = 0xFFFFFFFFu;
    CivmlMapEventFn map_fn = nullptr;
    uint32_t    map_state_calls = 0;
    CivmlHostApi api;

    Host() : api() {
        api.struct_size = sizeof(CivmlHostApi);
        api.abi_version = CIVML_ABI_VERSION;
        api.log = &Host::log_fn;
        api.option_get = &Host::option_fn;
        api.request_disable = &Host::disable_fn;
        api.session_gate = &Host::gate_fn;
        api.tick_register = &Host::tick_fn_register;
        api.python_call = &Host::call_fn;
        api.interpose = &Host::interpose_fn;
        api.host_info = &Host::host_info_fn;
        api.site_verify = &Host::site_fn;
        api.map_watch = &Host::map_watch_fn;
        api.map_state = &Host::map_state_fn;
        map_state.struct_size = sizeof map_state;
        map_state.watch = CIVML_MAPWATCH_ON;
    }
    CivmlModule* handle() { return reinterpret_cast<CivmlModule*>(this); }
    static Host* of(CivmlModule* m) { return reinterpret_cast<Host*>(m); }

    bool logged(const char* needle) const {
        for (uint32_t i = 0; i < log_count && i < 16; ++i) {
            if (strstr(lines[i], needle) != nullptr) {
                return true;
            }
        }
        return false;
    }

    uint32_t lines_warned() const {
        uint32_t n = 0;
        for (uint32_t i = 0; i < log_count && i < 16; ++i) {
            n += levels[i] == CIVML_LOG_WARN ? 1u : 0u;
        }
        return n;
    }

    static void CIVML_CDECL log_fn(CivmlModule* self, uint32_t level, const char* text) {
        Host* h = of(self);
        ++h->total_calls;
        if (h->log_count < 16) {
            strncpy(h->lines[h->log_count], text, sizeof h->lines[0] - 1);
            h->levels[h->log_count] = level;
        }
        ++h->log_count;
        h->last_level = level;
    }
    static CivmlStatus CIVML_CDECL option_fn(CivmlModule* self, const char* key, char* out, uint32_t cap, uint32_t* len) {
        Host* h = of(self);
        ++h->total_calls;
        ++h->option_calls;
        for (uint32_t i = 0; i < 8 && h->options[i][0] != nullptr; ++i) {
            if (strcmp(h->options[i][0], key) == 0) {
                const uint32_t n = static_cast<uint32_t>(strlen(h->options[i][1]));
                *len = n;
                if (n + 1 > cap) {
                    return CIVML_ERR_BUFFER;
                }
                memcpy(out, h->options[i][1], n + 1);
                return CIVML_OK;
            }
        }
        return CIVML_ERR_NOT_FOUND;
    }
    static CivmlStatus CIVML_CDECL disable_fn(CivmlModule* self, const char* reason) {
        Host* h = of(self);
        ++h->total_calls;
        ++h->disable_calls;
        strncpy(h->disable_reason, reason, sizeof h->disable_reason - 1);
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL gate_fn(CivmlModule* self, uint32_t* verdict, uint32_t* kind) {
        Host* h = of(self);
        ++h->total_calls;
        ++h->gate_calls;
        *verdict = h->gate_verdict;
        *kind = h->gate_kind;
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL tick_fn_register(CivmlModule* self, CivmlTickFn fn, uint32_t flags) {
        Host* h = of(self);
        ++h->total_calls;
        ++h->tick_registers;
        h->tick_fn = fn;
        h->tick_flags = flags;
        return h->tick_status;
    }
    static CivmlStatus CIVML_CDECL call_fn(CivmlModule* self, const char* m, const char* f, uint32_t flags, int32_t* result) {
        Host* h = of(self);
        ++h->total_calls;
        ++h->python_calls;
        strncpy(h->py_module, m, sizeof h->py_module - 1);
        strncpy(h->py_function, f, sizeof h->py_function - 1);
        h->py_flags = flags;
        const bool next = strcmp(f, "automationNext") == 0;
        h->next_calls += next ? 1u : 0u;
        *result = next ? h->next_code : 0;
        return h->call_status;
    }
    static CivmlStatus CIVML_CDECL interpose_fn(CivmlModule* self, const char* name, void* replacement, void** original_out) {
        Host* h = of(self);
        ++h->total_calls;
        ++h->interposes;
        strncpy(h->interpose_name, name, sizeof h->interpose_name - 1);
        h->interpose_replacement = replacement;
        h->interpose_original = original_out;
        return h->interpose_status;
    }
    static CivmlStatus CIVML_CDECL map_watch_fn(CivmlModule* self, CivmlMapEventFn fn, uint32_t flags) {
        Host* h = of(self);
        ++h->total_calls;
        ++h->map_watches;
        h->map_watch_flags = flags;
        if (h->map_watch_status == CIVML_OK) {
            h->map_fn = fn;
        }
        return h->map_watch_status;
    }
    static CivmlStatus CIVML_CDECL map_state_fn(CivmlModule* self, CivmlMapState* out) {
        Host* h = of(self);
        ++h->total_calls;
        ++h->map_state_calls;
        if (out == nullptr || out->struct_size < sizeof(CivmlMapState)) {
            return CIVML_ERR_ARGUMENT;
        }
        *out = h->map_state;
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL host_info_fn(CivmlModule* self, CivmlHostInfo* out) {
        Host* h = of(self);
        ++h->total_calls;
        if (h->exe_base == nullptr) {
            return CIVML_ERR_UNSUPPORTED;
        }
        out->exe_base = h->exe_base;
        out->exe_image_size = h->exe_size;
        out->exe_build_label = h->label;
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL site_fn(CivmlModule* self, const CivmlSite* site, void** address) {
        Host* h = of(self);
        ++h->total_calls;
        ++h->site_calls;
        if (site == nullptr || site->image != CIVML_IMAGE_EXE || site->kind != CIVML_SITE_WINDOW || site->offset != 0 ||
            site->window == nullptr || address == nullptr) {
            ++h->site_bad;
            return CIVML_ERR_ARGUMENT;
        }
        const uint32_t rva = site->window->rva;
        if (h->site_first_rva == 0xFFFFFFFFu) {
            h->site_first_rva = rva;
        }
        h->site_min_rva = rva < h->site_min_rva ? rva : h->site_min_rva;
        h->site_max_end = rva + site->window->length > h->site_max_end ? rva + site->window->length : h->site_max_end;
        h->site_misaligned += rva % 16 != 0 ? 1u : 0u;
        if (!h->in_phase) {
            ++h->site_refused;
            return CIVML_ERR_PHASE;   // the loader's answer outside its callbacks: from the tick, every call (core/modhost.cpp)
        }
        return CIVML_ERR_MISMATCH;
    }
};

// A fake exe image below 4 GiB (the module reads the 32-bit game's addresses): DOS and PE headers and one `.text` section at
// rva 0x1000, 0x400 bytes. Synthetic; nothing of the game.
uint8_t* fake_exe() {
    static uint8_t* image = nullptr;
    if (image == nullptr) {
        void* p = mmap(nullptr, 0x2000, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_32BIT, -1, 0);
        TK_CHECK(p != MAP_FAILED);
        image = static_cast<uint8_t*>(p);
        memset(image, 0, 0x2000);
        image[0] = 'M';
        image[1] = 'Z';
        image[0x3c] = 0x80;
        memcpy(image + 0x80, "PE\0\0", 4);
        image[0x80 + 6] = 1;       // one section
        image[0x80 + 20] = 0xe0;   // the optional header's size
        uint8_t* sec = image + 0x80 + 24 + 0xe0;
        memcpy(sec, ".text\0\0\0", 8);
        sec[9] = 0x04;             // virtual size 0x400
        sec[13] = 0x10;            // rva 0x1000
    }
    return image;
}

void with_exe(Host* h) {
    h->exe_base = fake_exe();
    h->exe_size = 0x2000;
}

// One phase delivered to the module as the loader delivers it: in `context`, with site_verify answering for its length.
CivmlStatus deliver(Host* h, uint32_t phase, uint32_t context = CIVML_CTX_C) {
    CivmlPhaseInfo info = {};
    info.struct_size = sizeof info;
    info.phase = phase;
    info.context = context;
    h->in_phase = true;
    const CivmlStatus st = module_on_phase(h->handle(), &info);
    h->in_phase = false;
    return st;
}

// The game DLL's export the replacement forwards to.
uint32_t g_original_calls = 0;
void* g_original_utility = nullptr;
void CIVML_THISCALL fake_set_dll_iface(void*, void* utility) {
    ++g_original_calls;
    g_original_utility = utility;
}

void test_the_descriptor_is_the_constant_the_sidecar_states() {
    const CivmlModuleDescriptor* d = module_describe();
    TK_CHECK(d != nullptr);
    TK_CHECK_EQ(d->struct_size, static_cast<uint32_t>(sizeof(CivmlModuleDescriptor)));
    TK_CHECK(strcmp(d->name, "automation") == 0);
    TK_CHECK(strcmp(d->version, "0.1.0") == 0);
    TK_CHECK_EQ(d->abi_required, 0x00010003u);   // ABI 1.3: the map watch (map_watch, map_state); tick_register and python_call are 1.0
    // The module spells its own minimum instead of using the vendored header's, so a re-vendor never raises it.
    // Both images: it calls the exe's interface and interposes a mod-DLL export, which the loader allows only a module whose
    // target includes the mod DLL (SDK-001 11.8). Not an adapter: no mod-adapter need, no scope.
    TK_CHECK_EQ(d->target_kind, static_cast<uint32_t>(CIVML_TARGET_BOTH));
    TK_CHECK_EQ(d->effect, static_cast<uint32_t>(CIVML_EFFECT_GAMESTATE));   // CEF-005 item 9
    TK_CHECK_EQ(d->state, static_cast<uint32_t>(CIVML_STATE_NONE));
    TK_CHECK_EQ(d->needs, static_cast<uint32_t>(CIVML_NEEDS_PYTHON_READY | CIVML_NEEDS_SESSION_GATE));
    TK_CHECK(d->mod_scope == nullptr);
    TK_CHECK(module_describe() == d);   // the same constant every time
}

void test_the_marker_is_in_the_image_and_equals_the_header() {
    TK_CHECK(strcmp(civ4cef_automation_marker, CIV4CEF_AUTOMATION_MARKER) == 0);
    TK_CHECK(strcmp(civ4cef_automation_marker, "CIV4CEF-TEST-AUTOMATION") == 0);
}

// CEF-005 item 31: a switched-off module is mapped and described and never initialised. Describing needs no loader at all
// (the function takes no argument), and the phase handler and shutdown of a module that never ran touch nothing.
void test_a_module_that_is_only_described_and_shut_down_calls_nothing() {
    Host h;
    (void)module_describe();
    TK_CHECK_EQ(h.total_calls, 0u);
    TK_CHECK_EQ(module_on_phase(h.handle(), nullptr), CIVML_OK);
    module_shutdown(h.handle());
    TK_CHECK_EQ(h.total_calls, 0u);
}

void test_enabled_starts_the_menu_pump_and_registers_one_tick_with_flags_zero() {
    Host h;
    with_exe(&h);
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.tick_registers, 1u);
    TK_CHECK_EQ(h.tick_flags, 0u);   // the loader's flags are reserved and must be 0
    TK_CHECK(h.tick_fn != nullptr);
    TK_CHECK_EQ(h.log_count, 3u);   // three lines, saying what runs
    TK_CHECK(h.logged("automation: menu pump on"));
    TK_CHECK(h.logged("automation: map-watch registered"));
    TK_CHECK(h.logged("automation: interface capture on"));
    TK_CHECK_EQ(h.lines_warned(), 0u);
    TK_CHECK_EQ(h.last_level, static_cast<uint32_t>(CIVML_LOG_INFO));
    TK_CHECK_EQ(h.python_calls, 0u);   // registering calls nothing: the loader's tick does, later
    TK_CHECK_EQ(h.disable_calls, 0u);
}

// Owner decision 2026-12-08: the module has no options. It never asks the loader for one, whatever the section holds, and
// a host that carries the old keys (`menu_pump=false`, `load=true`, ...) changes nothing: the pump still starts.
void test_the_module_reads_no_option_and_old_switch_keys_change_nothing() {
    Host h;
    const char* keys[5] = {"menu_pump", "load", "menu", "quit", "fog"};
    for (uint32_t i = 0; i < 5 && i < 8; ++i) {
        h.options[i][0] = keys[i];
        h.options[i][1] = "false";
    }
    with_exe(&h);
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.option_calls, 0u);
    TK_CHECK_EQ(h.tick_registers, 1u);
    TK_CHECK(h.logged("automation: menu pump on"));
    TK_CHECK_EQ(h.lines_warned(), 0u);
}

// The table may even lack option_get: the module needs only the gate, the tick and python_call.
void test_a_loader_table_without_option_get_still_starts_the_module() {
    Host h;
    h.api.option_get = nullptr;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.tick_registers, 1u);
    TK_CHECK_EQ(h.disable_calls, 0u);
}

void test_the_registered_tick_goes_through_the_gate_to_python_call_by_name() {
    Host h;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    h.call_status = CIVML_ERR_NOT_FOUND;   // only to see the pump's call alone: it is refused, so the channel is not asked
    h.tick_fn(h.handle(), 5000);
    TK_CHECK_EQ(h.gate_calls, 1u);
    TK_CHECK_EQ(h.python_calls, 1u);
    TK_CHECK(strcmp(h.py_module, "AgentRepl") == 0);
    TK_CHECK(strcmp(h.py_function, "onMenuTick") == 0);
    TK_CHECK_EQ(h.py_flags, static_cast<uint32_t>(CIVML_PYCALL_IMPORT));
    TK_CHECK_EQ(h.next_calls, 0u);
    h.call_status = CIVML_OK;
    h.tick_fn(h.handle(), 5250);
    TK_CHECK(h.logged("menu-pump answered"));
    TK_CHECK_EQ(h.gate_calls, 2u);   // read again on every tick, never kept
    // The pump's call reached the console, so channel P asked AgentRepl for a command on the same tick, after it, by name.
    TK_CHECK_EQ(h.python_calls, 3u);
    TK_CHECK_EQ(h.next_calls, 1u);
    TK_CHECK(strcmp(h.py_function, "automationNext") == 0);
    TK_CHECK_EQ(h.py_flags, 0u);
}

// CEF-005 item 10: one interposition of the game DLL's setDLLIFace export, registered from module_init; the replacement keeps
// the pointer and forwards to the export the loader resolved; holding it calls nothing.
void test_init_interposes_set_dll_iface_and_the_replacement_captures_and_forwards() {
    Host h;
    with_exe(&h);
    fakeiface::reset();
    g_original_calls = 0;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.interposes, 1u);
    TK_CHECK(strcmp(h.interpose_name, "?setDLLIFace@CvGlobals@@QAEXPAVCvDLLUtilityIFaceBase@@@Z") == 0);
    TK_CHECK(h.interpose_replacement != nullptr);
    TK_CHECK(h.interpose_original != nullptr);
    *h.interpose_original = reinterpret_cast<void*>(&fake_set_dll_iface);   // what the loader writes at arming
    const auto replacement = reinterpret_cast<civml::ThiscallFn<void, void*>>(h.interpose_replacement);
    int globals = 0;
    replacement(&globals, &fakeiface::g_utility);
    TK_CHECK_EQ(g_original_calls, 1u);
    TK_CHECK(g_original_utility == &fakeiface::g_utility);
    TK_CHECK(h.logged("automation: interface captured"));
    TK_CHECK_EQ(fakeiface::g.total(), 0u);   // holding the pointer calls nothing
    replacement(&globals, &fakeiface::g_utility);   // the same pointer again: no second line
    TK_CHECK_EQ(g_original_calls, 2u);
    uint32_t captured_lines = 0;
    for (uint32_t i = 0; i < h.log_count && i < 16; ++i) {
        captured_lines += strstr(h.lines[i], "interface captured") != nullptr ? 1u : 0u;
    }
    TK_CHECK_EQ(captured_lines, 1u);
    replacement(&globals, nullptr);
    TK_CHECK(h.logged("automation: interface released"));
    TK_CHECK(g_original_utility == nullptr);
}

// CEF-005 item 10 acceptance and review L1: the fake interface's vtable lies outside the fake exe's image (the fake vtables are the test
// binary's data), so a command handed over is refused before its table is read, and nothing on the interface is called.
void test_a_command_against_an_interface_outside_the_exe_image_is_refused() {
    Host h;
    with_exe(&h);
    fakeiface::reset();
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    *h.interpose_original = reinterpret_cast<void*>(&fake_set_dll_iface);
    const auto replacement = reinterpret_cast<civml::ThiscallFn<void, void*>>(h.interpose_replacement);
    replacement(nullptr, &fakeiface::g_utility);
    h.next_code = 2;   // quit
    h.tick_fn(h.handle(), 5000);
    TK_CHECK_EQ(h.next_calls, 1u);
    TK_CHECK(h.logged("automation: command=quit seq=1 result=vtable-outside-image"));
    TK_CHECK_EQ(fakeiface::g.total(), 0u);
    TK_CHECK_EQ(h.disable_calls, 0u);
}

// Review L3: the loader resolves the original before the replacement can run (HOST-003 item 6), so a null original should be
// unreachable; if it happens the game DLL did not get its interface, and that is said in one ERROR line, never swallowed.
void test_a_missing_original_is_an_error_line_not_a_silent_swallow() {
    Host h;
    with_exe(&h);
    fakeiface::reset();
    g_original_calls = 0;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK(*h.interpose_original == nullptr);   // the loader has not written it
    const auto replacement = reinterpret_cast<civml::ThiscallFn<void, void*>>(h.interpose_replacement);
    replacement(nullptr, &fakeiface::g_utility);
    TK_CHECK(h.logged("automation: setDLLIFace not forwarded reason=original-missing"));
    TK_CHECK_EQ(h.last_level, static_cast<uint32_t>(CIVML_LOG_ERROR));
    TK_CHECK_EQ(g_original_calls, 0u);
    TK_CHECK_EQ(fakeiface::g.total(), 0u);
}

// Review L3: after module_shutdown the module holds no loader table, so a late call of the replacement (the loader reverts
// the interposition first, so this should not happen) logs nothing through it and still forwards.
void test_nothing_is_logged_through_the_loader_after_shutdown() {
    Host h;
    with_exe(&h);
    fakeiface::reset();
    g_original_calls = 0;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    *h.interpose_original = reinterpret_cast<void*>(&fake_set_dll_iface);
    const auto replacement = reinterpret_cast<civml::ThiscallFn<void, void*>>(h.interpose_replacement);
    module_shutdown(h.handle());
    const uint32_t before = h.log_count;
    replacement(nullptr, &fakeiface::g_utility);
    TK_CHECK_EQ(h.log_count, before);
    TK_CHECK_EQ(g_original_calls, 1u);
}

void test_a_command_before_any_capture_is_refused_not_captured() {
    Host h;
    with_exe(&h);
    fakeiface::reset();
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    h.next_code = 1;
    h.tick_fn(h.handle(), 5000);
    TK_CHECK(h.logged("automation: command=menu seq=1 result=interface-not-captured"));
}

void test_a_command_in_hotseat_is_refused_by_kind() {
    Host h;
    with_exe(&h);
    fakeiface::reset();
    h.gate_kind = CIVML_SESSION_HOTSEAT;   // the pump runs in hotseat; commands do not
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    h.next_code = 2;
    h.tick_fn(h.handle(), 5000);
    TK_CHECK(h.logged("menu-pump answered"));
    TK_CHECK(h.logged("automation: command=quit seq=1 result=gate-kind kind=3"));
}

// A refused registration leaves the module running: the pump still starts, and commands refuse (S4's "S4-late" outcome).
void test_a_refused_interposition_leaves_the_pump_running() {
    Host h;
    with_exe(&h);
    h.interpose_status = CIVML_ERR_NOT_PERMITTED;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.tick_registers, 1u);
    TK_CHECK(h.logged("automation: interface capture off reason=interpose-refused status="));
    TK_CHECK_EQ(h.lines_warned(), 1u);
}

// No `.text` (host_info refused, or headers that do not parse): one warning, and every command refuses `text-unknown`.
void test_an_unreadable_exe_text_is_one_warning_and_commands_refuse() {
    Host h;
    fakeiface::reset();
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK(h.logged("automation: the exe's .text was not found"));
    TK_CHECK_EQ(h.lines_warned(), 1u);
    *h.interpose_original = reinterpret_cast<void*>(&fake_set_dll_iface);
    reinterpret_cast<civml::ThiscallFn<void, void*>>(h.interpose_replacement)(nullptr, &fakeiface::g_utility);
    h.next_code = 4;
    h.tick_fn(h.handle(), 5000);
    TK_CHECK(h.logged("automation: command=load-quick seq=1 result=text-unknown"));
    TK_CHECK_EQ(fakeiface::g.total(), 0u);
}

void test_a_network_game_gets_no_python_call() {
    Host h;
    h.gate_verdict = CIVML_GATE_INERT;
    h.gate_kind = CIVML_SESSION_MULTI;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    for (uint32_t t = 0; t < 5; ++t) {
        h.tick_fn(h.handle(), 10000 + t * 100000);
    }
    TK_CHECK_EQ(h.python_calls, 0u);   // CEF-005 item 9: every command is refused in a network or PBEM game
    TK_CHECK(h.logged("reason=gate-inert kind=2"));
    TK_CHECK_EQ(h.disable_calls, 0u);
}

void test_a_refused_call_is_one_line_and_never_a_disable() {
    Host h;
    h.call_status = CIVML_ERR_NOT_FOUND;   // AgentRepl is not importable (stock game, console not installed)
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    const uint32_t before = h.log_count;
    const uint32_t warned = h.lines_warned();
    for (uint32_t t = 0; t < 6; ++t) {
        h.tick_fn(h.handle(), 10000 + t * 100000);
    }
    TK_CHECK_EQ(h.log_count, before + 2u);   // the one refusal line, and the map watch's state line of the first tick
    TK_CHECK(h.logged("reason=console-not-found"));
    TK_CHECK(h.logged("automation: map-watch state=on"));
    TK_CHECK_EQ(h.lines_warned(), warned + 1u);   // the refusal is the one warning the ticks add
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.python_calls, 6u);   // and retried each time it is due
}

void test_a_refused_registration_disables_the_module_with_one_reason() {
    Host h;
    h.tick_status = CIVML_ERR_CONFLICT;
    module_init(h.handle(), &h.api);
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK(strcmp(h.disable_reason, "tick-register-refused") == 0);
}

// The fill commands through the real module (codes 5 and 6). The fake loader answers site_verify only inside a phase delivery
// and CIVML_ERR_PHASE everywhere else, as the real one does (a tick is not a loader callback). The routines are located from the
// module's `code-ready` phase handler: on a build whose table has no window of its own (Steam) the GOG window is scanned over the
// fake exe's `.text`, at 16-aligned rvas inside it only, as exe windows at offset 0; on GOG the table's RVA is asked first. The
// command, from the tick, only reads the answer: no site_verify is made from the tick (the live-run defect, 2026-12-14).
void test_the_fill_commands_locate_at_code_ready_and_never_from_the_tick() {
    {
        Host h;
        with_exe(&h);
        h.label = "steam-53869b61";
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        TK_CHECK_EQ(h.site_calls, 0u);                // module_init locates nothing (the loader would refuse it there)
        TK_CHECK_EQ(deliver(&h, CIVML_PHASE_CODE_READY), CIVML_OK);
        TK_CHECK(h.logged("automation: window name=automation-fill-light not-located by=scan matches=0 stride=16 asked="));
        TK_CHECK(h.logged("automation: window name=automation-fill-rebuild not-located by=scan matches=0 stride=16 asked="));
        TK_CHECK(h.site_calls > 0u);
        TK_CHECK_EQ(h.site_refused, 0u);
        TK_CHECK_EQ(h.site_bad, 0u);
        TK_CHECK_EQ(h.site_misaligned, 0u);
        TK_CHECK(h.site_min_rva >= 0x1000u);          // the fake `.text` is [0x1000, 0x1400)
        TK_CHECK(h.site_max_end <= 0x1400u);
        const uint32_t asked = h.site_calls;
        TK_CHECK_EQ(deliver(&h, CIVML_PHASE_PYTHON_READY), CIVML_OK);   // a later phase: the answer is kept
        TK_CHECK_EQ(h.site_calls, asked);
        h.next_code = 5;
        h.tick_fn(h.handle(), 5000);
        TK_CHECK(h.logged("automation: accepted command=fill-light seq=1"));
        TK_CHECK(h.logged("automation: command=fill-light seq=1 result=window-missing"));
        TK_CHECK_EQ(h.site_calls, asked);             // nothing asked from the tick
        TK_CHECK_EQ(h.site_refused, 0u);
    }
    {
        Host h;
        with_exe(&h);
        h.label = "gog-4a0c27e6";
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        TK_CHECK_EQ(deliver(&h, CIVML_PHASE_CODE_READY), CIVML_OK);
        const CivmlWindow* light = civml_sig_find(civ4cef::automation::kReferenceBuild, civ4cef::automation::kWindowFillLight);
        TK_CHECK(light != nullptr);
        TK_CHECK_EQ(h.site_first_rva, light != nullptr ? light->rva : 0u);   // the table's own RVA for this build, first (light, then rebuild)
        h.next_code = 6;
        h.tick_fn(h.handle(), 5000);
        TK_CHECK(h.logged("automation: command=fill-rebuild seq=1 result=window-missing"));
    }
    {
        // A label too long to be one is no label: the reference build's window, scanned.
        static char long_label[100];
        memset(long_label, 'x', sizeof long_label - 1);
        Host h;
        with_exe(&h);
        h.label = long_label;
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        TK_CHECK_EQ(deliver(&h, CIVML_PHASE_CODE_READY), CIVML_OK);
        TK_CHECK(h.logged("not-located by=scan"));
    }
    {
        // No code-ready (or only phases that are not context C, or shutdown): nothing is located, and a command is
        // `window-missing reason=not-scanned` with no site_verify from the tick.
        Host h;
        with_exe(&h);
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        TK_CHECK_EQ(deliver(&h, CIVML_PHASE_LOADED), CIVML_OK);
        TK_CHECK_EQ(deliver(&h, CIVML_PHASE_GAMEDLL_MAPPED, CIVML_CTX_B), CIVML_OK);
        TK_CHECK_EQ(deliver(&h, CIVML_PHASE_SHUTDOWN), CIVML_OK);
        TK_CHECK_EQ(h.site_calls, 0u);
        h.next_code = 5;
        h.tick_fn(h.handle(), 5000);
        TK_CHECK(h.logged("automation: window name=automation-fill-light not-located by=none matches=0 reason=not-scanned"));
        TK_CHECK(h.logged("automation: command=fill-light seq=1 result=window-missing"));
        TK_CHECK_EQ(h.site_calls, 0u);
    }
    {
        // Hotseat: refused by kind; nothing is called.
        Host h;
        with_exe(&h);
        h.gate_kind = CIVML_SESSION_HOTSEAT;
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        TK_CHECK_EQ(deliver(&h, CIVML_PHASE_CODE_READY), CIVML_OK);
        const uint32_t asked = h.site_calls;
        h.next_code = 5;
        h.tick_fn(h.handle(), 5000);
        TK_CHECK_EQ(h.site_calls, asked);
        TK_CHECK(h.logged("automation: command=fill-light seq=1 result=gate-kind kind=3"));
        TK_CHECK(!h.logged("automation: accepted"));
    }
}

}  // namespace

// The general load line (AUT-002 Decision 5, core/map_report.h): one map handler registered in module_init with flags 0; a READY
// writes one `map-ready` line and calls nothing else (a loader event is not a game call, CEF-005 item 10); the tick writes the
// watch's state once.
void test_the_map_handler_writes_the_load_line_and_calls_nothing_in_the_game() {
    Host h;
    with_exe(&h);
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.map_watches, 1u);
    TK_CHECK_EQ(h.map_watch_flags, 0u);
    TK_CHECK(h.map_fn != nullptr);
    const uint32_t before = h.total_calls;
    const uint32_t py = h.python_calls;
    fakeiface::reset();
    CivmlMapEvent e = {};
    e.struct_size = sizeof e;
    e.event = CIVML_MAP_EV_READY;
    e.origin = CIVML_MAP_ORIGIN_LOAD;
    e.game = 2;
    e.new_maps = 1;
    e.loads = 1;
    e.resets = 1;
    h.map_fn(h.handle(), &e);
    TK_CHECK(h.logged("automation: map-ready origin=load game=2 new-maps=1 loads=1 resets=1 missed=0"));
    TK_CHECK_EQ(h.total_calls, before + 1u);   // the log line and nothing else
    TK_CHECK_EQ(h.python_calls, py);
    TK_CHECK_EQ(fakeiface::g.total(), 0u);
    e.event = CIVML_MAP_EV_INIT_BEGIN;          // the other events write nothing
    h.map_fn(h.handle(), &e);
    TK_CHECK_EQ(h.total_calls, before + 1u);
    h.tick_fn(h.handle(), 5000);
    TK_CHECK_EQ(h.map_state_calls, 1u);
    TK_CHECK(h.logged("automation: map-watch state=on game=0 loads=0 missed=0"));
}

// A refused registration is one WARN line; the rest of the module runs, and the tick still reports the watch's state.
void test_a_refused_map_watch_registration_is_one_warning_and_the_module_runs() {
    Host h;
    with_exe(&h);
    h.map_watch_status = CIVML_ERR_PHASE;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.tick_registers, 1u);
    TK_CHECK(h.logged("automation: map-watch off reason=register-refused status=3"));
    TK_CHECK_EQ(h.lines_warned(), 1u);
}

// A table without the map watch is never called through a null pointer: one WARN line and no state line from the tick.
void test_a_table_without_the_map_watch_is_one_warning() {
    Host h;
    with_exe(&h);
    h.api.map_watch = nullptr;
    h.api.map_state = nullptr;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK(h.logged("automation: map-watch off reason=register-refused status=9"));
    h.tick_fn(h.handle(), 5000);
    TK_CHECK(!h.logged("automation: map-watch state="));
}

int main() {
    TK_RUN(test_the_descriptor_is_the_constant_the_sidecar_states);
    TK_RUN(test_the_marker_is_in_the_image_and_equals_the_header);
    TK_RUN(test_a_module_that_is_only_described_and_shut_down_calls_nothing);
    TK_RUN(test_enabled_starts_the_menu_pump_and_registers_one_tick_with_flags_zero);
    TK_RUN(test_the_module_reads_no_option_and_old_switch_keys_change_nothing);
    TK_RUN(test_a_loader_table_without_option_get_still_starts_the_module);
    TK_RUN(test_the_registered_tick_goes_through_the_gate_to_python_call_by_name);
    TK_RUN(test_init_interposes_set_dll_iface_and_the_replacement_captures_and_forwards);
    TK_RUN(test_a_command_against_an_interface_outside_the_exe_image_is_refused);
    TK_RUN(test_a_missing_original_is_an_error_line_not_a_silent_swallow);
    TK_RUN(test_nothing_is_logged_through_the_loader_after_shutdown);
    TK_RUN(test_a_command_before_any_capture_is_refused_not_captured);
    TK_RUN(test_a_command_in_hotseat_is_refused_by_kind);
    TK_RUN(test_a_refused_interposition_leaves_the_pump_running);
    TK_RUN(test_an_unreadable_exe_text_is_one_warning_and_commands_refuse);
    TK_RUN(test_a_network_game_gets_no_python_call);
    TK_RUN(test_a_refused_call_is_one_line_and_never_a_disable);
    TK_RUN(test_a_refused_registration_disables_the_module_with_one_reason);
    TK_RUN(test_the_fill_commands_locate_at_code_ready_and_never_from_the_tick);
    TK_RUN(test_the_map_handler_writes_the_load_line_and_calls_nothing_in_the_game);
    TK_RUN(test_a_refused_map_watch_registration_is_one_warning_and_the_module_runs);
    TK_RUN(test_a_table_without_the_map_watch_is_one_warning);
    return tk_finish();
}

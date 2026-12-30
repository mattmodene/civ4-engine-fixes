// modules/automation/module.cpp
//
// Purpose: the agent-automation module's four loader entry points (CEF-005): released only in the separate developer
//          package, one DLL (`automation.dll`). It has NO options (owner, 2026-12-08): it is either loaded and enabled, and
//          then every feature it is built with runs, or it is not. The loader's own `enabled` key is the only switch.
//          Built today: the menu pump, which asks the loader for a tick (`tick_register`) and from each tick
//          drives AgentRepl's menu entry through the loader's `python_call` (names only, SDK-003 item 14); the capture of
//          the exe's utility interface (CEF-005 item 10: the game DLL's exported `CvGlobals::setDLLIFace` interposed through
//          the loader, the pointer kept, nothing called without a command); and the command channel, channel P (CEF-005
//          items 11 and 12: after each pump call that reached the console, AgentRepl's `automationNext` is asked for a
//          command, and `menu`, `quit` and `load-quick` act through the captured interface, in single player only,
//          after the vtable check; code 3, the retired `load`, is refused with `route-removed` and calls nothing; codes 5
//          `fill-light` and 6 `fill-rebuild` call the exe's two direct terrain-fill routines, located by the module's own
//          hashed windows from its `code-ready` phase handler (never from the tick, where the loader refuses `site_verify`), in single player only, after their guards, core/direct_fill.h); and the
//          general load line (AUT-002 Decision 5, core/map_report.h): the module registers a handler with the loader's map
//          watch and writes `automation: map-ready origin=... game=... loads=... missed=...` for every map the loader closes,
//          and the watch's state from the tick. `fog` is later work and is not in the binary. ABI 1.3 is the
//          contract the module needs (`abi_required`: the map watch is ABI 1.3).
//
//          Rules this file keeps (CEF-005 items 8, 14 and 31; each is held by a test or a gate):
//          - `DllMain` is the shared do-nothing entry point of vendor/loader/lib/fixkit, and `module_describe` returns a constant
//            descriptor with no side effect (it only reads the marker, so the linker keeps it). A module the loader
//            switched off is mapped and described but never initialised, so it logs nothing.
//          - `module_init` reads no option (the module declares none): it finds the exe's `.text` from the exe's own
//            headers (`host_info`, vendor/loader/lib/fixkit/pe_text.h), registers the tick, the map handler and the setDLLIFace
//            interposition, and logs what runs.
//          - The map handler calls nothing in the game: a loader event is not a game call (CEF-005 item 10). It reads the
//            event and logs one line.
//          - The module never ends the process: it has no exit path of any kind, by any name (a Python name, a Win32
//            call, a C library call). A quit (the `quit` command, core/command.h) is `SetDone(true)` through the game's own
//            interface and nothing else, so the loader still delivers its shutdown phase. `make check-automation-no-exit`
//            holds this over every source under modules/automation/.
//          - It never creates, writes or removes AgentRepl's `ENABLE` or `ENABLE_WRITE`, and opens no file: the console
//            checks them itself on every poll.
//          - Its signature windows are compiled in (vendor/loader/lib/sigtable/sigtable.h; the table of the `automation-*` windows only,
//            mk/automation-sigtable.mk): it reads no file for them and writes no engine byte; the loader's `site_verify`
//            checks a window, read-only.
// Authors: Matt Modene (@mattmodene)

#include "vendor/loader/lib/fixkit/disable.h"
#include "vendor/loader/lib/fixkit/pe_text.h"
#include "vendor/loader/lib/fixkit/text.h"
#include "vendor/loader/lib/fixkit/window_scan.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "modules/automation/core/command.h"
#include "modules/automation/core/direct_fill.h"
#include "modules/automation/core/iface.h"
#include "modules/automation/core/map_report.h"
#include "modules/automation/core/pump.h"
#include "modules/automation/marker.h"
#include "vendor/loader/sdk/civml_sdk.h"
#include "vendor/loader/sdk/civml_thiscall.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

// The marker the developer-package gates look for (marker.h): defined here, read in module_describe.
CIV4CEF_AUTOMATION_MARKER_DEFINE

namespace {

using civml::LogText;
using civ4cef::automation::ChannelPort;
using civ4cef::automation::CommandChannel;
using civ4cef::automation::DirectFill;
using civ4cef::automation::ExeInterface;
using civ4cef::automation::FillPort;
using civ4cef::automation::MapReport;
using civ4cef::automation::MapReportPort;
using civ4cef::automation::MenuPump;
using civ4cef::automation::PumpPort;
using civ4cef::automation::AddressRange;

// The descriptor (SDK-001 11.4; the sidecar automation.module.ini states the same facts and `check-automation-package`
// compares them). target: both images. The module patches no code; it calls the exe's utility interface (the exe image) and
// interposes the game DLL's `setDLLIFace` export on the exe's delay-import slot, which the loader permits only to a module
// whose target includes the mod DLL (SDK-001 11.8 `interpose`, HOST-003 item 6). It is not an adapter: no `mod-adapter` need
// and no scope, so it is not held and its module_init runs at the first safe point, before the game DLL loads; the
// interposition is armed at `gamedll-mapped` and put in place by the loader's answer to the exe's own GetProcAddress, so the
// exe's first setDLLIFace call reaches it (spike S4 observes this). effect and state:
// CEF-002 item 2 / CEF-005 item 9, it loads saves and may quit the game, so `gamestate`, and it holds no state of its own
// (`none`). needs: the Python bridge (it drives AgentRepl through it) and the session gate (the loader refuses its Python
// calls in a network or PBEM game). abi_required: 1.3, because the module registers with the loader's map watch (`map_watch` and
// `map_state`, which ABI 1.3 appended; the tick and `python_call` are 1.0), spelled out and not CIVML_ABI_VERSION, so a later
// re-vendor of the SDK header cannot raise the minimum without a change here, in the sidecar and in the package check.
constexpr uint32_t kAbiRequired = (CIVML_ABI_MAJOR << 16) | 3u;

const CivmlModuleDescriptor kDescriptor = {
    sizeof(CivmlModuleDescriptor),
    kAbiRequired,
    "automation",
    "0.1.0",
    CIVML_TARGET_BOTH,
    CIVML_EFFECT_GAMESTATE,
    CIVML_STATE_NONE,
    CIVML_NEEDS_PYTHON_READY | CIVML_NEEDS_SESSION_GATE,
    nullptr,
};

CivmlModule*        g_self = nullptr;
const CivmlHostApi* g_api = nullptr;
MenuPump            g_pump;      // constant-initialised (constexpr constructors): no start-up code
ExeInterface        g_iface;
CommandChannel      g_channel;
DirectFill          g_fill;
MapReport           g_report;    // the general load line (core/map_report.h)
void*               g_set_dll_iface_original = nullptr;   // the loader writes the export's address here (interpose)
// A copy of the exe build label the loader reports (`host_info`; the SDK does not say how long its pointer stays valid). Empty:
// none, or too long to be one; the fill commands then use the reference build's windows and scan.
constexpr uint32_t  kLabelCapacity = 64;
char                g_build_label[kLabelCapacity] = {};

// The pump's port: each function is one HostApi function, reached through the table the loader handed over.
CivmlStatus port_gate(void*, uint32_t* verdict, uint32_t* kind) {
    return g_api->session_gate(g_self, verdict, kind);
}
CivmlStatus port_call(void*, const char* module, const char* function, uint32_t flags, int32_t* result) {
    return g_api->python_call(g_self, module, function, flags, result);
}
void port_log(void*, uint32_t level, const char* text) {
    g_api->log(g_self, level, text);
}
CivmlStatus port_map_state(void*, CivmlMapState* out) {
    return g_api->map_state(g_self, out);
}

// The direct-fill commands' port (core/direct_fill.h): the module's own signature table, the loader's read-only window
// verification, a plain read of the process's memory and the call of the routine.
const CivmlWindow* fill_window(void*, const char* name, bool* this_build) {
    const CivmlWindow* w = g_build_label[0] != '\0' ? civml_sig_find(g_build_label, name) : nullptr;
    *this_build = w != nullptr;
    return w != nullptr ? w : civml_sig_find(civ4cef::automation::kReferenceBuild, name);
}
CivmlStatus fill_verify(void*, const CivmlWindow& window, uint32_t rva) {
    return civml::exe_window_status(g_api, g_self, window, rva);   // vendor/loader/lib/fixkit/window_scan.h
}
// A plain load, as the routine's own reads: the module has no import to ask whether a page is mapped (its import allow-list is
// empty), so the guards reject only null, low and unaligned pointers (core/direct_fill.h).
bool fill_read(void*, uintptr_t address, uint32_t* out) {
    if (address == 0) {
        return false;
    }
    __builtin_memcpy(out, reinterpret_cast<const void*>(address), sizeof *out);
    return true;
}
// The routine is `void __cdecl f(void)` [binary: GOG exe]: no argument, no register read on entry, a plain
// return. Called on the Python thread, from the tick (core/command.h, "WHERE THE COMMANDS RUN").
void fill_invoke(void*, uintptr_t entry) {
    reinterpret_cast<void(CIVML_CDECL*)(void)>(entry)();
}

void CIVML_CDECL on_tick(CivmlModule*, uint32_t now_ms) {
    g_pump.tick(now_ms);
    g_channel.tick(g_pump.reached_console(), g_pump.kind());
    g_report.tick();   // the map watch's state line, when it changed (an in-memory read of the loader's counters)
}

// The loader's map event (context C, on the game thread, inside the exe's map call): the general load line, nothing else. It
// calls nothing in the game: receiving a loader event is not a game call (CEF-005 item 10). After module_shutdown the
// loader delivers nothing more.
void CIVML_CDECL on_map_event(CivmlModule*, const CivmlMapEvent* event) {
    g_report.on_event(event);
}

// The replacement of the game DLL's `CvGlobals::setDLLIFace(CvDLLUtilityIFaceBase*)` on the exe's delay-import slot: keep the
// pointer, say so once per change, and forward to the export the loader resolved by name. It calls nothing on the interface.
// The loader resolves the original before it can run (HOST-003 item 6), so a missing one should be unreachable; if it
// happens the game DLL is left without its interface, and that is said in an ERROR line, never swallowed (review L3). After
// module_shutdown the module holds no loader table (`g_api` null), so a late call logs nothing and only forwards.
void CIVML_THISCALL on_set_dll_iface(void* globals, void* utility) {
    const bool changed = utility != g_iface.utility();
    g_iface.capture(utility);
    const CivmlHostApi* const api = g_api;
    if (changed && api != nullptr) {
        api->log(g_self, CIVML_LOG_INFO,
                 utility != nullptr ? "automation: interface captured" : "automation: interface released (null)");
    }
    if (g_set_dll_iface_original != nullptr) {
        reinterpret_cast<void(CIVML_THISCALL*)(void*, void*)>(g_set_dll_iface_original)(globals, utility);
    } else if (api != nullptr) {
        api->log(g_self, CIVML_LOG_ERROR, "automation: setDLLIFace not forwarded reason=original-missing");
    }
}

// The module's own process memory: the exe's headers are mapped where the loader says the exe is.
const void* exe_view(void*, uint32_t address, uint32_t length) {
    if (address == 0 || address + length < address) {
        return nullptr;
    }
    return reinterpret_cast<const void*>(static_cast<uintptr_t>(address));
}

// The exe's image and its `.text`, from its own headers, into `iface`; both left empty (every command then refuses
// `text-unknown`) when they cannot be read. The image bounds the vtable check (core/iface.h, review L1).
void find_exe(CivmlModule* self, const CivmlHostApi* api, ExeInterface* iface) {
    CivmlHostInfo info = {};
    info.struct_size = sizeof info;
    if (api->host_info == nullptr || api->host_info(self, &info) != CIVML_OK) {
        return;
    }
    if (info.exe_build_label != nullptr) {
        uint32_t n = 0;
        while (n + 1 < kLabelCapacity && info.exe_build_label[n] != '\0') {
            g_build_label[n] = info.exe_build_label[n];
            ++n;
        }
        // A label that does not fit is no label: the reference build's windows and the scan are used instead.
        g_build_label[info.exe_build_label[n] == '\0' ? n : 0] = '\0';
    }
    const uintptr_t base = reinterpret_cast<uintptr_t>(info.exe_base);
    if (base == 0 || base > 0xFFFFFFFFu || static_cast<uint64_t>(base) + info.exe_image_size > 0x100000000ull) {
        return;
    }
    civml::TextRange text = {};
    const civml::MemoryView mem = {&exe_view, nullptr};
    if (!civml::find_text_section(mem, static_cast<uint32_t>(base), info.exe_image_size, &text)) {
        return;
    }
    iface->set_exe(AddressRange{base, base + info.exe_image_size}, AddressRange{base + text.rva, base + text.rva + text.size});
}

}  // namespace

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void) {
    (void)CIV4CEF_AUTOMATION_MARKER_TOUCH();   // keeps the marker in the image (marker.h, retention rule); no effect
    return &kDescriptor;
}

CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api) {
    using namespace civ4cef;
    g_self = self;
    g_api = api;
    const PumpPort port = {nullptr, &port_gate, &port_call, &port_log};
    g_pump.attach(port);
    g_iface.reset();
    for (uint32_t i = 0; i < kLabelCapacity; ++i) {
        g_build_label[i] = '\0';
    }
    find_exe(self, api, &g_iface);
    const FillPort fill = {nullptr, &fill_window, &fill_verify, &fill_read, &fill_invoke, &port_log};
    g_fill.attach(fill, &g_iface);
    const ChannelPort channel = {nullptr, &port_call, &port_log};
    g_channel.attach(channel, &g_iface, &g_fill);
    g_set_dll_iface_original = nullptr;
    // The loader refuses this module before module_init on a table older than 1.3 (abi_required); a table that still lacks the
    // map watch is answered with the WARN line below, never with a call through a null pointer.
    const bool watch_api = CIVML_HAS_FIELD(CivmlHostApi, api, map_state) && api->map_watch != nullptr && api->map_state != nullptr;
    const MapReportPort report = {nullptr, watch_api ? &port_map_state : nullptr, &port_log};
    g_report.attach(report);
    const CivmlStatus st = api->tick_register(self, &on_tick, 0);
    if (st != CIVML_OK) {
        LogText detail;
        detail.put_u32("status=", st);
        return self_disable(self, api, "tick-register-refused", detail.buf);
    }
    api->log(self, CIVML_LOG_INFO, "automation: menu pump on (AgentRepl.onMenuTick, at most four calls a second)");
    // The general load line (AUT-002 Decision 5). A refused registration leaves the rest running; the harness then sees no
    // `map-watch state=on` line and says it cannot see a load.
    const CivmlStatus mw = watch_api ? api->map_watch(self, &on_map_event, 0) : CIVML_ERR_UNSUPPORTED;
    if (mw != CIVML_OK) {
        LogText line;
        line.put_u32("automation: map-watch off reason=register-refused status=", mw);
        api->log(self, CIVML_LOG_WARN, line.buf);
    } else {
        api->log(self, CIVML_LOG_INFO, "automation: map-watch registered (one map-ready line per map the loader closes)");
    }
    if (!g_iface.known()) {
        api->log(self, CIVML_LOG_WARN, "automation: the exe's .text was not found; every command refuses (text-unknown)");
    }
    // The capture (CEF-005 item 10). A refused registration leaves the pump running: commands then refuse with
    // `interface-not-captured`, the outcome spike S4 calls "S4-late".
    const CivmlStatus ip = api->interpose(self, civ4cef::automation::kSetDllIfaceExport,
                                          reinterpret_cast<void*>(&on_set_dll_iface), &g_set_dll_iface_original);
    if (ip != CIVML_OK) {
        LogText line;
        line.put_u32("automation: interface capture off reason=interpose-refused status=", ip);
        api->log(self, CIVML_LOG_WARN, line.buf);
    } else {
        api->log(self, CIVML_LOG_INFO, "automation: interface capture on (setDLLIFace); commands on (AgentRepl.automationNext)");
    }
    return CIVML_OK;
}

// The direct-fill routines are located here and nowhere else (core/direct_fill.h, "WHEN THEY ARE LOCATED"): a phase handler in
// context C from `code-ready` on is a loader callback in which an exe `site_verify` answers; the tick, where the commands run, is
// not (every call there is CIVML_ERR_PHASE). `locate_all` asks only for a routine still unknown, so after `code-ready` the later
// phases cost nothing unless the loader refused. `shutdown` is left alone. A module that never ran (no loader table) does nothing.
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule*, const CivmlPhaseInfo* info) {
    if (info != nullptr && g_api != nullptr && info->context == CIVML_CTX_C && info->phase >= CIVML_PHASE_CODE_READY &&
        info->phase != CIVML_PHASE_SHUTDOWN) {
        g_fill.locate_all();
    }
    return CIVML_OK;
}

CIVML_MODULE_EXPORT void module_shutdown(CivmlModule*) {
    // The loader reverts the interposition and stops delivering the tick; the module holds no file and no other resource.
    // The pointer it held is forgotten, so nothing could call through it afterwards, and so is the loader's table, so a
    // late call of the replacement logs nothing through it (review L3).
    g_iface.capture(nullptr);
    g_api = nullptr;
}

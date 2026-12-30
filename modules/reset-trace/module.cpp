// modules/reset-trace/module.cpp
//
// Purpose: the reset-trace test module's four loader entry points (FIX-001 ledger row 24): a TEST-ONLY module, built
//          only by `make build TEST_BUILD=1` (build/test/reset-trace.dll), staged only by `make stage-test` as part of the
//          kind=test stage (CEF-006 items 2 to 5) and listed only by a `purpose=test` profile. It traces the renderer's device
//          reset: one `CIV4CEF-TEST-TRACE reset n=<n> at=<enter|exit>` line around each call of `NiDX9Renderer::Recreate`
//          (core/reset_trace.h), and nothing else. It never touches the minimap's fix path: it is its own module with its own
//          exe plan, so a detour the loader refuses, or a window that cannot be found, disables or idles only this module.
//          It declares no option: the loader's `enabled` key is the only switch.
//          Rules this file keeps:
//          - `DllMain` is the shared do-nothing entry point of vendor/loader/lib/fixkit; `module_describe` returns a constant descriptor with
//            no side effect (it only reads the marker, so the linker keeps it).
//          - The module declares the loader's needs bit `after-code-ready` (CIVML_NEEDS_AFTER_CODE_READY, loader ABI 1.2, so
//            abi_required is 1.2): the loader holds it at start and starts it as soon as `code-ready` is delivered, which is when
//            `site_verify` answers for the exe, so the run-time scan of the Steam `.text` (vendor/loader/lib/fixkit/window_scan.h) can precede
//            the registration in `module_init`. It is not an adapter: it has no mod-DLL write permission (a mod-DLL window or
//            scan site is refused) and it does not wait for, or need, a mod DLL.
//          - A window that is missing or ambiguous, or a detour the loader refuses at registration, is one WARN line and the
//            module goes on idle (`module_init` returns OK, nothing registered). A refusal at application (after `module_init`)
//            reverts this module alone (SDK-001 11.8).
//          - The thunk logs through the loader's `log` and returns the engine routine's whole `eax`.
// Authors: Matt Modene (@mattmodene)

#ifdef CIV4CEF_TEST_BUILD

#include "vendor/loader/lib/fixkit/engine_call.h"
#include "vendor/loader/lib/fixkit/pe_text.h"
#include "vendor/loader/lib/fixkit/window_scan.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "modules/reset-trace/core/reset_trace.h"
#include "vendor/loader/sdk/civml_sdk.h"
#include "vendor/loader/sdk/civml_thiscall.h"

// The one string a test-build DLL must hold (tools/stagelib.py ORACLE_MARKER; `make check-test-stage` requires it), defined as an
// object and read in module_describe so the linker keeps it.
extern "C" {
extern const char civ4cef_reset_trace_marker[];
const char civ4cef_reset_trace_marker[] = "CIV4CEF-TEST-ORACLE";
}

namespace {

using namespace civ4cef::reset_trace;

// The descriptor (SDK-001 11.4; the sidecar modules/reset-trace/test/reset-trace.module.ini states the same facts and
// `make check-sidecars` compares them). target: the exe (one exe detour). presentation, no state: it only logs.
// needs: `after-code-ready` (see the file comment: started once `code-ready` is delivered). abi_required 1.2, the minor that appended
// the bit, spelled out as every module here.
constexpr uint32_t kAbiRequired = (CIVML_ABI_MAJOR << 16) | 2u;

const CivmlModuleDescriptor kDescriptor = {
    sizeof(CivmlModuleDescriptor),
    kAbiRequired,
    "reset-trace",
    "0.1.0",
    CIVML_TARGET_EXE,
    CIVML_EFFECT_PRESENTATION,
    CIVML_STATE_NONE,
    CIVML_NEEDS_AFTER_CODE_READY,
    nullptr,
};

CivmlModule*        g_self = nullptr;
const CivmlHostApi* g_api = nullptr;
ResetTrace          g_reset = {0, 0};
void*               g_recreate_original = nullptr;   // the loader writes the engine's own Recreate here
CivmlWindow         g_window = {};                   // the located window, kept until the exe plan is applied (static storage)
constexpr uint32_t  kLabelCapacity = 64;
char                g_build_label[kLabelCapacity] = {};

void trace_log(uint32_t level, const char* text) {
    const CivmlHostApi* const api = g_api;
    if (api != nullptr && api->log != nullptr) {
        api->log(g_self, level, text);
    }
}

// The renderer's Recreate is thiscall with no stack argument and a bool result: the thunk logs around the engine's own call and
// hands its whole `eax` back.
uint32_t CIVML_THISCALL recreate_thunk(void* renderer) {
    char           line[96];
    const uint32_t n = reset_enter(&g_reset);
    format_reset(n, true, line, sizeof line);
    trace_log(CIVML_LOG_INFO, line);
    const uint32_t result = reinterpret_cast<civml::ThiscallFn<uint32_t>>(g_recreate_original)(renderer);
    reset_exit(&g_reset);
    format_reset(n, false, line, sizeof line);
    trace_log(CIVML_LOG_INFO, line);
    return result;
}

// The registration's port: the module's own table, the loader's read-only verification and its detour.
const CivmlWindow* port_window(void*, bool* this_build) {
    const CivmlWindow* w = g_build_label[0] != '\0' ? civml_sig_find(g_build_label, kWindowRecreate) : nullptr;
    *this_build = w != nullptr;
    return w != nullptr ? w : civml_sig_find(kReferenceBuild, kWindowRecreate);
}
bool port_hit(void*, const CivmlWindow& window, uint32_t rva) {
    return civml::exe_window_hit(g_api, g_self, window, rva);
}
CivmlStatus port_detour(void*, const CivmlWindow* window, void* replacement, void** original_out) {
    CivmlSite site = {};
    site.struct_size = sizeof site;
    site.image = CIVML_IMAGE_EXE;
    site.kind = CIVML_SITE_WINDOW;
    site.window = window;
    return g_api->detour(g_self, &site, replacement, original_out);
}
void port_log(void*, uint32_t level, const char* text) {
    trace_log(level, text);
}

// The module's own process memory: the exe's headers are mapped where the loader says the exe is.
const void* exe_view(void*, uint32_t address, uint32_t length) {
    if (address == 0 || address + length < address) {
        return nullptr;
    }
    return reinterpret_cast<const void*>(static_cast<uintptr_t>(address));
}

// The exe's `.text` from its own headers, and the build label the loader reports. False: `.text` not found.
bool find_text(CivmlModule* self, const CivmlHostApi* api, civml::TextRange* text) {
    CivmlHostInfo info = {};
    info.struct_size = sizeof info;
    if (api->host_info == nullptr || api->host_info(self, &info) != CIVML_OK) {
        return false;
    }
    if (info.exe_build_label != nullptr) {
        uint32_t n = 0;
        while (n + 1 < kLabelCapacity && info.exe_build_label[n] != '\0') {
            g_build_label[n] = info.exe_build_label[n];
            ++n;
        }
        // A label that does not fit is no label: the reference build's window and the scan are used instead.
        g_build_label[info.exe_build_label[n] == '\0' ? n : 0] = '\0';
    }
    const uintptr_t base = reinterpret_cast<uintptr_t>(info.exe_base);
    if (base == 0 || base > 0xFFFFFFFFu || static_cast<uint64_t>(base) + info.exe_image_size > 0x100000000ull) {
        return false;
    }
    const civml::MemoryView mem = {&exe_view, nullptr};
    return civml::find_text_section(mem, static_cast<uint32_t>(base), info.exe_image_size, text);
}

}  // namespace

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void) {
    (void)*reinterpret_cast<const volatile char*>(civ4cef_reset_trace_marker);   // keeps the marker in the image; no effect
    return &kDescriptor;
}

CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api) {
    g_self = self;
    g_api = api;
    g_reset = ResetTrace{0, 0};
    g_recreate_original = nullptr;
    for (uint32_t i = 0; i < kLabelCapacity; ++i) {
        g_build_label[i] = '\0';
    }
    civml::TextRange text = {0, 0};
    if (!find_text(self, api, &text)) {
        // No `.text`, no scan, no detour: the trace is off, the module idles (one WARN line).
        api->log(self, CIVML_LOG_WARN, "CIV4CEF-TEST-TRACE reset trace off reason=text-unknown");
        return CIVML_OK;
    }
    const Port port = {nullptr, &port_window, &port_hit, &port_detour, &port_log};
    (void)register_trace(port, text, &g_window, reinterpret_cast<void*>(&recreate_thunk), &g_recreate_original);
    return CIVML_OK;
}

CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule*, const CivmlPhaseInfo*) {
    return CIVML_OK;
}

CIVML_MODULE_EXPORT void module_shutdown(CivmlModule*) {
    // The loader reverts the detour; the module holds no file and no other resource. After this the thunk logs nothing.
    g_api = nullptr;
}

#endif  // CIV4CEF_TEST_BUILD

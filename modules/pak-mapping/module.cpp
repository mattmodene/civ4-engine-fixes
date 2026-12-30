// modules/pak-mapping/module.cpp
//
// Purpose: the four loader entry points of the pak-mapping module (FIX-004; docs/pak-mapping-fix-design.md), for the Steam and GOG
//          builds. The engine maps its start-up archives before it looks up the ini key `DisablePAKMemoryMapping`. The module points
//          the call that leads to the first archive open at a small stub, which looks the key up with the engine's own two routines on
//          the ini object the game has already loaded, decides, and jumps on to the original target. No options, no state: the ini key
//          alone is the switch, and nothing changes while it is 0 or absent.
//          WRITES TO GAME DATA, both through the loader's `data_write` (core/pak_mapping.cpp), never by a store of the module's: the
//          flag byte, claimed with `data_claim` in `module_init` and set to 0 only when the key disables mapping; and the ini
//          object's current group (a heap word, not claimed), put back to what it was after the lookups.
//          Rules this file keeps: `DllMain` is the fix kit's do-nothing entry point; `module_describe` returns a constant descriptor;
//          `needs` = after-code-ready, so `site_verify` and `data_claim` answer for the exe in `module_init`; any failed check
//          registers no patch and leaves the module idle.
// Authors: Matt Modene (@mattmodene)

#include "modules/pak-mapping/core/pak_mapping.h"
#include "modules/pak-mapping/stub.h"
#include "vendor/loader/lib/fixkit/text.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "vendor/loader/sdk/civml_sdk.h"

extern "C" {
uint32_t civ4cef_pakmap_target = 0;   // where the stub jumps: the call's original target
}

namespace {

using namespace civ4cef::pak_mapping;

constexpr uint32_t kAbiRequired = (CIVML_ABI_MAJOR << 16) | 7u;   // 1.7: data_claim and data_write

const CivmlModuleDescriptor kDescriptor = {
    sizeof(CivmlModuleDescriptor),
    kAbiRequired,
    "pak-mapping",
    "0.1.0",
    CIVML_TARGET_EXE,
    CIVML_EFFECT_PRESENTATION,
    CIVML_STATE_NONE,
    CIVML_NEEDS_AFTER_CODE_READY,
    nullptr,
};

CivmlModule*        g_self = nullptr;
const CivmlHostApi* g_api = nullptr;
const char*         g_build_label = "";   // the loader's string, valid for the process
Sites               g_sites = {};
CivmlWindow         g_window = {};        // the patched window, kept until the exe plan is applied
bool                g_armed = false;      // the patch is registered
uint32_t            g_stub_ran = 0;       // set by the stub's function, on the game's thread; read at python-ready
bool                g_not_reached_logged = false;

void module_log(uint32_t level, const char* text) {
    const CivmlHostApi* const api = g_api;
    if (api != nullptr && api->log != nullptr) {
        api->log(g_self, level, text);
    }
}

bool section_lookup(void*, const char* section_name, void* data) {
    return civ4cef_pakmap_section(g_sites.section_lookup, section_name, data) != 0;
}
bool key_lookup(void*, void* data, const char* key_name, int32_t* out) {
    return civ4cef_pakmap_key(g_sites.key_lookup, data, key_name, out) != 0;
}

const CivmlWindow* port_window(void*, const char* name) {
    return civml_sig_find(g_build_label, name);
}
CivmlSite exe_site(const CivmlWindow& window, uint32_t offset) {
    CivmlSite site = {};
    site.struct_size = sizeof site;
    site.image = CIVML_IMAGE_EXE;
    site.kind = CIVML_SITE_WINDOW;
    site.offset = offset;
    site.window = &window;
    return site;
}
bool port_verify(void*, const CivmlWindow& window, uint32_t* address) {
    const CivmlSite site = exe_site(window, 0);
    void*           at = nullptr;
    if (g_api->site_verify == nullptr || g_api->site_verify(g_self, &site, &at) != CIVML_OK) {
        return false;
    }
    *address = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(at));
    return true;
}
// Reads verified code of this process only.
uint32_t port_read32(void*, uint32_t address) {
    uint32_t value = 0;
    __builtin_memcpy(&value, reinterpret_cast<const void*>(static_cast<uintptr_t>(address)), sizeof value);
    return value;
}
CivmlStatus port_patch(void*, const CivmlWindow& window, uint32_t offset, const uint8_t* bytes, uint32_t length) {
    if (g_api->patch == nullptr) {
        return CIVML_ERR_UNSUPPORTED;
    }
    const CivmlSite site = exe_site(window, offset);
    return g_api->patch(g_self, &site, bytes, length);
}
CivmlStatus port_claim(void*, uint32_t address, uint32_t length) {
    return g_api->data_claim(g_self, reinterpret_cast<void*>(static_cast<uintptr_t>(address)), length);
}
CivmlStatus data_write(void*, uint32_t address, const void* expected, const void* value, uint32_t length) {
    return g_api->data_write(g_self, reinterpret_cast<void*>(static_cast<uintptr_t>(address)), expected, value, length);
}
void port_log(void*, uint32_t level, const char* text) {
    module_log(level, text);
}

}  // namespace

// Called by the stub, on the game's thread, inside the start-up function's frame, before the file catalog init.
extern "C" void civ4cef_pakmap_on_catalog_call(uint32_t app) {
    if (g_api == nullptr) {
        return;   // shut down: read and write nothing
    }
    __atomic_store_n(&g_stub_ran, 1u, __ATOMIC_RELEASE);
    const volatile uint8_t* const flag = reinterpret_cast<const volatile uint8_t*>(static_cast<uintptr_t>(g_sites.flag));
    const Engine  engine = {nullptr, &section_lookup, &key_lookup, &data_write};
    const Outcome outcome = on_catalog_call(reinterpret_cast<const uint8_t*>(static_cast<uintptr_t>(app)), flag, g_sites.flag, engine);
    char          line[176];
    format_catalog_call(outcome, line, sizeof line);
    module_log(is_refusal(outcome) ? CIVML_LOG_WARN : CIVML_LOG_INFO, line);
}

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void) {
    return &kDescriptor;
}

CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api) {
    g_self = self;
    g_api = api;
    g_build_label = "";
    g_sites = Sites{};
    g_armed = false;
    g_stub_ran = 0;
    g_not_reached_logged = false;
    civ4cef_pakmap_target = 0;
    if (!CIVML_HAS_FIELD(CivmlHostApi, api, data_write) || api->data_claim == nullptr || api->data_write == nullptr) {
        module_log(CIVML_LOG_ERROR, "the loader's HostApi has no data_claim and data_write (ABI 1.7); not starting");
        return CIVML_ERR_UNSUPPORTED;
    }
    CivmlHostInfo info = {};
    info.struct_size = sizeof info;
    if (api->host_info != nullptr && api->host_info(self, &info) == CIVML_OK && info.exe_build_label != nullptr) {
        g_build_label = info.exe_build_label;
    }
    const Port port = {nullptr, &port_window, &port_verify, &port_read32, &port_claim, &port_patch, &port_log};
    const uint32_t stub = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(&civ4cef_pakmap_stub));
    // The patch is applied only after this returns, so the target set below is in place before the stub can run.
    if (register_patch(port, g_build_label, stub, &g_window, &g_sites)) {
        civ4cef_pakmap_target = g_sites.call_target;
        g_armed = true;
    }
    return CIVML_OK;
}

// The file catalog is initialised long before the game's Python is published: a stub that has not run by then will not.
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule*, const CivmlPhaseInfo* phase) {
    if (phase->phase == CIVML_PHASE_PYTHON_READY && g_armed && !g_not_reached_logged &&
        __atomic_load_n(&g_stub_ran, __ATOMIC_ACQUIRE) == 0) {
        g_not_reached_logged = true;
        module_log(CIVML_LOG_WARN, "not-reached: the patched call had not run by python-ready");
    }
    return CIVML_OK;
}

CIVML_MODULE_EXPORT void module_shutdown(CivmlModule*) {
    // The loader reverts the patch. Nothing else is undone: the current group was put back at the call, and the game's own later
    // store writes the flag from the same ini value. The stub's target stays: a call already in the stub must still have
    // somewhere to go.
    g_api = nullptr;
}

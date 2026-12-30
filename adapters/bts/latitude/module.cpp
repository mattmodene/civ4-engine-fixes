// adapters/bts/latitude/module.cpp
//
// Purpose: the stock Beyond the Sword latitude adapter (FIX-002 items 1 to 4, CEF-003): one thin DLL over lib/latitude.
//          It supplies what is per DLL and nothing else: the identity set (builds.h), the one detour (the plot's
//          latitude function, by the hashed window at its entry, ladder rank 6: the stock DLL ships no PDB) and the
//          plot's row. Validation, the band mapping (formula kind: percent degrees), the cache, the handler of the loader's
//          map watch, the Python reads and the capability `latitude-rows/1` (announced at `gamedll-ready`, only while the
//          watch is ON) are the library's. Any mismatch disables this module and the game
//          runs unmodified. The map's top and bottom latitude getters are never called or detoured here: they are
//          folded with unrelated code, and the library reads the band's ends through Python (FIX-002 item 4).
// Authors: Matt Modene (@mattmodene)
//
// Permission (CEF-003 item 7): the stock game DLL is covered by the maintainer's Civilization IV permission itself
// (2026-11-28 and the patching decision of the same day; FIX-002 item 10). See README.md.

#include <string.h>

#include "adapters/bts/latitude/builds.h"
#include "adapters/bts/latitude/replacement.h"
#include "vendor/loader/lib/fixkit/disable.h"
#include "vendor/loader/lib/fixkit/mod_gate.h"
#include "vendor/loader/lib/fixkit/text.h"
#include "lib/latitude/latitude.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "vendor/loader/sdk/civml_sdk.h"
#include "vendor/loader/sdk/civml_thiscall.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace bts_latitude {

uint32_t g_row_offset = 0;
void*    g_original = nullptr;

namespace {

typedef int32_t(CIVML_THISCALL* LatitudeFn)(void* plot);

}  // namespace

int32_t CIVML_THISCALL latitude_replacement(void* plot) {
    if (plot != nullptr && g_row_offset != 0) {
        int16_t row = 0;
        memcpy(&row, static_cast<const uint8_t*>(plot) + g_row_offset, sizeof row);
        int32_t degrees = 0;
        if (latitude::lookup(row, &degrees)) {
            return degrees;
        }
    }
    return reinterpret_cast<LatitudeFn>(g_original)(plot);
}

}  // namespace bts_latitude
}  // namespace civ4cef

namespace {

// The name of this adapter's window in the compile-in table (signatures/dll-<label>/latitude.sighash).
constexpr const char* kWindowName = "latitude";

// The descriptor (SDK-001 11.4). target: the mod DLL image (the stock game DLL is the DLL the loader treats as the mod
// DLL). effect and state: CEF-002 (it changes a rule, `gamestate`; what it holds is re-read from the map script at each
// load, `derived`). needs: the game DLL ready; there is no PDB map (hashed window, rank 6), and the session gate (CEF-002 item 3: the loader decides
// per game; inert means pass-through). abi_required: 1.3, because the library registers with the loader's map watch (HostApi
// `map_watch` and `map_state`, SDK-001 item 11.8, which ABI 1.3 appended; the module also reads the active mod, `mod_folder`, 1.1), so
// the loader refuses it before module_init on a core without them; spelled out and not CIVML_ABI_VERSION: a re-vendor of the SDK
// header must not raise its minimum.
constexpr uint32_t kAbiRequired = (CIVML_ABI_MAJOR << 16) | 3u;

// The mods this adapter supports: the sidecar's `mods` key (SDK-004 item 4), `base` for the unmodded game. On any other mod, and on an
// active mod the host cannot name, it applies nothing and asks to be disabled (`mod-not-supported`).
constexpr const char* kMods[] = {"base"};

const CivmlModuleDescriptor kDescriptor = {
    sizeof(CivmlModuleDescriptor),
    kAbiRequired,
    "bts-latitude",
    "0.1.0",
    CIVML_TARGET_MOD_DLL,
    CIVML_EFFECT_GAMESTATE,
    CIVML_STATE_DERIVED,
    CIVML_NEEDS_GAMEDLL_READY | CIVML_NEEDS_SESSION_GATE,
    &civ4cef::bts_latitude::kScope,
};

CivmlModule*        g_self = nullptr;  // for module_shutdown, which the loader calls with the handle only
const CivmlHostApi* g_api = nullptr;
bool                g_placed = false;  // module_init got as far as registering everything: only then does `gamedll-ready` announce

}  // namespace

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void) {
    return &kDescriptor;
}

CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api) {
    using namespace civ4cef;
    g_self = self;
    g_api = api;
    g_placed = false;
    // First, before anything is registered: the stock game's adapter does nothing on a mod (SDK-001 item 11.8, CEF-003 item 5).
    CivmlStatus stood_down = CIVML_OK;
    if (!mod_gate(self, api, kMods, static_cast<uint32_t>(sizeof kMods / sizeof kMods[0]), &stood_down)) {
        return stood_down;
    }
    CivmlModDllIdentity id = {};
    id.struct_size = sizeof id;
    if (!CIVML_HAS_FIELD(CivmlHostApi, api, moddll_identity) || api->moddll_identity == nullptr ||
        api->moddll_identity(self, &id) != CIVML_OK) {
        return self_disable(self, api, "mod-dll-identity-unreadable", "");
    }
    const bts_latitude::Build* build = bts_latitude::find_build(id.guid, id.age);
    if (build == nullptr) {
        return self_disable(self, api, "build-not-supported", "");
    }
    if (build->row_offset == 0) {
        return self_disable(self, api, "no-row-offset", build->sig_label);
    }
    if (!latitude::bridge_available(api)) {
        return self_disable(self, api, "python-bridge-absent", "");
    }
    const CivmlWindow* window = civml_sig_find(build->sig_label, kWindowName);
    if (window == nullptr) {
        return self_disable(self, api, "no-window", build->sig_label);
    }

    // The one detour: the plot's latitude function, by its hashed entry window (offset 0, the window's rva is the image
    // address the build read recorded). The loader verifies the window before it writes anything.
    CivmlSite site = {};
    site.struct_size = sizeof site;
    site.image = CIVML_IMAGE_MOD_DLL;
    site.kind = CIVML_SITE_WINDOW;
    site.offset = 0;
    site.window = window;
    bts_latitude::g_row_offset = build->row_offset;
    const CivmlStatus placed =
        api->detour(self, &site, reinterpret_cast<void*>(&bts_latitude::latitude_replacement), &bts_latitude::g_original);
    if (placed != CIVML_OK) {
        Text<24> detail;
        detail.put_u32("status=", placed);
        return self_disable(self, api, "detour-refused", detail.buf);
    }

    // Last: the handler of the loader's map watch. The capability is announced at `gamedll-ready` (module_on_phase), after the
    // loader has committed the plan and armed the watch, and only while the watch is ON.
    const char*        failed = "";
    const CivmlStatus armed = latitude::install(self, api, latitude::kPercentDegrees, &failed);
    if (armed != CIVML_OK) {
        Text<24> detail;
        detail.put_u32("status=", armed);
        self_disable(self, api, "map-watch-refused", detail.buf);
        return armed;   // not CIVML_OK: the loader would apply the detour registered above and only then disable the module
    }
    g_placed = true;
    return CIVML_OK;
}

CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info) {
    // A module that stood down (another mod, an unknown build, any other self-disable) has placed nothing and announces nothing.
    if (info != nullptr && info->phase == CIVML_PHASE_GAMEDLL_READY && g_api != nullptr && g_placed) {
        const char* failed = "";
        const CivmlStatus announced = civ4cef::latitude::announce(self, g_api, &failed);
        if (announced != CIVML_OK) {
            return civml::self_disable(self, g_api, "capability-refused", failed);
        }
    }
    return CIVML_OK;
}

CIVML_MODULE_EXPORT void module_shutdown(CivmlModule*) {
    if (g_api != nullptr) {
        civ4cef::latitude::shutdown(g_self, g_api);  // withdraws `latitude-rows/1`; harmless when it was never announced
    }
}

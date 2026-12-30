// adapters/c2c/latitude/module.cpp
//
// Purpose: the Caveman2Cosmos latitude adapter (FIX-002 items 1 to 4, CEF-003 items 1 to 5, 7 and 9): one thin DLL over
//          lib/latitude. It supplies what is per DLL and nothing else: the one detour (the plot class's signed-minutes
//          function, located by its PDB symbol in the user's map, its committed hashed entry window verified at the symbol:
//          CIVML_SITE_PDB_SYMBOL) and the plot's row member, whose offset and type come from the same map (`field_info`). The
//          names are those of c2c-latitude.pdb-requests.txt. It declares no mod scope to the loader and
//          runs only on the mods its `mods` list names (mod_gate); no identity set or build gate. To the loader it is an adapter of whatever
//          mod DLL loads (CIVML_NEEDS_MOD_ADAPTER) that needs a PDB map (CIVML_NEEDS_PDB_MAP), and the mod DLL's GUID and age are
//          log context only. The gate is the verified plan (lib/pdbgate): the member bound at the declared type and the site
//          verified, both before anything is registered; otherwise the module stands down with `no-pdb-map`, `symbol-not-found`,
//          `offset-miss` or `type-mismatch` and the mod runs unmodified, with its stock latitudes. There is no other locator.
//          Validation, the band mapping, the cache, the handler of the loader's map watch, the Python reads and the capability
//          `latitude-rows/1` are the library's; the capability is announced at `gamedll-ready` (module_on_phase), after the loader
//          has committed the plan and armed the watch, only while the watch is ON, not in module_init. Any other failure disables
//          this module (self_disable) and the mod runs unmodified.
//          The shared minute-interpolation helper the mod's source also uses for longitude is never detoured: the
//          minutes function carries its own arithmetic (docs/latitude-coverage-c2c.md).
// Authors: Matt Modene (@mattmodene)
//
// Permission (CEF-003 item 7): the maintainer's Civilization IV permission of 2026-11-28, extended the same day to
// mods' game DLLs, and its Caveman2Cosmos-specific authorisation of 2026-12-02 (FIX-002 item 3). See README.md.

#include <stdint.h>
#include <string.h>

#include "adapters/c2c/latitude/builds.h"
#include "vendor/loader/lib/fixkit/disable.h"
#include "vendor/loader/lib/fixkit/mod_gate.h"
#include "vendor/loader/lib/fixkit/text.h"
#include "lib/latitude/latitude.h"
#include "lib/pdbgate/pdbgate.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "vendor/loader/sdk/civml_sdk.h"
#include "vendor/loader/sdk/civml_thiscall.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace {

// The committed hashed entry window (signatures/dll-<label>/latitude-minutes.sighash), reused as the PDB site's window.
constexpr const char* kWindowLabel = "c2c-r11687-6af40fb9";
constexpr const char* kWindowName = "latitude-minutes";

// The names looked up in the user's PDB map, as c2c-latitude.pdb-requests.txt asks for them.
constexpr const char* kSymbol = "?getLatitudeMinutes@CvPlot@@QBEHXZ";
constexpr const char* kRowMember = "CvPlot::m_iY";

// The descriptor (SDK-001 11.4). target: the mod DLL. effect and state: CEF-002 (it changes a rule, `gamestate`; what it
// holds is re-read from the map script at each load, `derived`). needs: the mod DLL mapped, a PDB map of it, the session gate
// (CEF-002 item 3: the loader decides per game; inert means pass-through) and the adapter role of whatever mod DLL loads (no
// identity set). abi_required: pdbgate::kAbiRequired (1.6, `field_info`; the map watch and `mod_folder` are older); the loader refuses the module before module_init on an older core.

// The mods this adapter supports: the sidecar's `mods` key (SDK-004 item 4). On any other mod, on the unmodded game and on an active
// mod the host cannot name, it applies nothing and asks to be disabled (`mod-not-supported`).
constexpr const char* kMods[] = {"Caveman2Cosmos"};

const CivmlModuleDescriptor kDescriptor = {
    sizeof(CivmlModuleDescriptor),
    civ4cef::pdbgate::kAbiRequired,
    "c2c-latitude",
    "0.1.0",
    CIVML_TARGET_MOD_DLL,
    CIVML_EFFECT_GAMESTATE,
    CIVML_STATE_DERIVED,
    CIVML_NEEDS_GAMEDLL_READY | CIVML_NEEDS_PDB_MAP | CIVML_NEEDS_SESSION_GATE | CIVML_NEEDS_MOD_ADAPTER,
    nullptr,   // no scope: exclusive with CIVML_NEEDS_MOD_ADAPTER (the loader refuses both, `adapter-scope-conflict`)
};

// The plot's row member as the user's map describes it, and where the original function was put (the SDK's `original_out`:
// static storage). Bound in module_init before the detour is registered.
CivmlFieldInfo g_row = {};
void*    g_original = nullptr;
CivmlModule*          g_self = nullptr;   // for module_shutdown, which the loader calls with the handle only
const CivmlHostApi*   g_api = nullptr;
bool                  g_placed = false;   // module_init got as far as registering everything: only then does `gamedll-ready` announce

typedef int32_t(CIVML_THISCALL* MinutesFn)(void* plot);

// The replacement. The plot's row is the signed 16-bit member bound from the map. Whatever the library says not to answer (no band,
// a map that wraps in Y, a core that is not installed) is the original's answer, unchanged.
int32_t CIVML_THISCALL minutes_replacement(void* plot) {
    if (plot != nullptr) {
        int16_t row = 0;   // the width and signedness module_init accepted
        memcpy(&row, static_cast<const uint8_t*>(plot) + g_row.offset, sizeof row);
        int32_t minutes = 0;
        if (civ4cef::latitude::lookup(row, &minutes)) {
            return minutes;
        }
    }
    return reinterpret_cast<MinutesFn>(g_original)(plot);
}

}  // namespace

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void) {
    return &kDescriptor;
}

CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api) {
    using namespace civ4cef;
    g_self = self;
    g_api = api;
    g_placed = false;
    // First, before anything is registered: the adapter applies nothing on another mod (SDK-001 item 11.8, CEF-003 item 5).
    CivmlStatus stood_down = CIVML_OK;
    if (!mod_gate(self, api, kMods, static_cast<uint32_t>(sizeof kMods / sizeof kMods[0]), &stood_down)) {
        return stood_down;
    }
    if (!latitude::bridge_available(api)) {
        return self_disable(self, api, "python-bridge-absent", "");
    }
    const CivmlWindow* committed = civml_sig_find(kWindowLabel, kWindowName);
    if (committed == nullptr) {
        return self_disable(self, api, "no-window", kWindowLabel);
    }

    // Log context only, never a gate: whether the mod DLL is a build with its own coverage read (FIX-002 item 3).
    // An unreadable identity is `unread`, and the module still attempts the site.
    bool read = false;
    if (CIVML_HAS_FIELD(CivmlHostApi, api, moddll_identity) && api->moddll_identity != nullptr) {
        CivmlModDllIdentity id = {};
        id.struct_size = sizeof id;
        read = api->moddll_identity(self, &id) == CIVML_OK && c2c_latitude::is_read_build(id.guid, id.age);
    }
    if (CIVML_HAS_FIELD(CivmlHostApi, api, log) && api->log != nullptr) {
        LogText t;
        t.put("attempting PDB-located site, coverage=");
        t.put(read ? "read" : "unread");
        api->log(self, CIVML_LOG_INFO, t.c_str());
    }

    // The verified plan, checked before anything is registered. The row member first: a mod DLL with no map is reported there.
    // Its declared type is a signed 16-bit integer.
    if (!pdbgate::bind_int_field(self, api, kRowMember, CIVML_SIZE_2, CIVML_SIGN_SIGNED, &g_row, &stood_down)) {
        return stood_down;
    }
    // A PDB site's window starts at the symbol, so its distance from the symbol is 0; the table's own rva is the build's.
    CivmlWindow window = *committed;
    window.rva = 0;
    CivmlSite site = {};
    site.struct_size = sizeof site;
    site.image = CIVML_IMAGE_MOD_DLL;
    site.kind = CIVML_SITE_PDB_SYMBOL;
    site.offset = 0;
    site.window = &window;
    site.symbol = kSymbol;
    if (!pdbgate::verify_site(self, api, &site, &stood_down)) {
        return stood_down;
    }
    // The one detour. The loader resolves and verifies the site again when it commits the plan.
    const CivmlStatus placed = api->detour(self, &site, reinterpret_cast<void*>(&minutes_replacement), &g_original);
    if (placed != CIVML_OK) {
        return pdbgate::stand_down(self, api, "detour-refused", kSymbol, placed);
    }

    // Last: the handler of the loader's map watch. The capability is NOT announced here: the loader commits the plan only
    // after module_init returns (and disables the module on a miss), so it is announced from the
    // `gamedll-ready` phase, which only a module that survived the commit receives (review L3, 2026-12-08), and by then the
    // loader has armed the watch, so `announce` can ask whether it is ON.
    const char* failed = "";
    const CivmlStatus armed = latitude::install(self, api, latitude::kSignedMinutes, &failed);
    if (armed != CIVML_OK) {
        LogText detail;
        detail.put_u32("status=", armed);
        self_disable(self, api, "map-watch-refused", detail.buf);
        return armed;   // not CIVML_OK: the loader would apply the detour registered above and only then disable the module
    }
    g_placed = true;
    return CIVML_OK;
}

CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info) {
    // A module that stood down (a mod it does not support, or any other self-disable) has placed nothing and announces nothing: the
    // loader settles its request at the next safe point, which can come after this phase is delivered.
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

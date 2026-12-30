// tests/bts-latitude/test_module.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the stock Beyond the Sword latitude adapter's module
//          (adapters/bts/latitude/module.cpp) against a fake loader, with the real compiled-in signature table and the
//          real library. What is proved: the descriptor (gamestate, derived, the identity set, ABI 1.3, the
//          session-gate need, no PDB map); a GOG and a Steam identity each place exactly the one detour (a window of
//          the mod image at offset 0, the table's own window), register with the loader's map watch and announce (at gamedll-ready, while the watch is ON)
//          `latitude-rows/1`; every other identity (the C2C DLL, another age, another GUID, an unreadable identity), a
//          missing bridge or session gate, a refused detour and a refused map-watch registration disable the module with one
//          reason and leave nothing announced; the replacement function reads the plot's row at the build's offset,
//          answers the stock formula over the band, and calls the original for everything the library passes
//          through; and the session gate's verdict is followed: inert at a new map or a load reads nothing and every
//          row passes through to the original (stock latitudes), active gives the band. The replacement is the same
//          function the loader's detour puts in the game's path, called here with a fake plot.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "adapters/bts/latitude/builds.h"
#include "adapters/bts/latitude/replacement.h"
#include "lib/latitude/latitude.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "tests/fixkit/fakehost.h"
#include "tests/latitude/fake_bridge.h"
#include "vendor/loader/sdk/civml_thiscall.h"
#include "vendor/loader/tests/native/testkit.h"

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);

using namespace civ4cef;

namespace {

typedef int32_t(CIVML_THISCALL* LatitudeFn)(void* plot);

// The fake exe's originals and the fake latitude function: the "original" the pass-through reaches.
uint32_t g_original_latitude_calls = 0;
constexpr int32_t kOriginalAnswer = 777;
int32_t CIVML_THISCALL fake_original_latitude(void*) {
    ++g_original_latitude_calls;
    return kOriginalAnswer;
}

// The stored bytes of a GUID text, by the Windows GUID structure's fields (a different route from the adapter's).
struct WinGuid {
    uint32_t d1;
    uint16_t d2;
    uint16_t d3;
    uint8_t  d4[8];
};
static_assert(sizeof(WinGuid) == 16, "the GUID structure has no padding");

void stored_bytes(const char* text, uint8_t out[16]) {
    unsigned d1 = 0, d2 = 0, d3 = 0, b[8] = {};
    const int n = sscanf(text, "%8x-%4x-%4x-%2x%2x-%2x%2x%2x%2x%2x%2x", &d1, &d2, &d3, &b[0], &b[1], &b[2], &b[3], &b[4], &b[5], &b[6], &b[7]);
    TK_CHECK_EQ(n, 11);
    WinGuid g = {};
    g.d1 = d1;
    g.d2 = static_cast<uint16_t>(d2);
    g.d3 = static_cast<uint16_t>(d3);
    for (unsigned i = 0; i < 8; ++i) {
        g.d4[i] = static_cast<uint8_t>(b[i]);
    }
    memcpy(out, &g, 16);
}

constexpr const char* kGogGuid = "8263F97A-31C1-4907-BA88-7DF71FCA058B";
constexpr const char* kSteamGuid = "B13880FE-CB0D-40D9-B9A2-647A1E077283";
constexpr const char* kC2cGuid = "54ACA6CD-5547-4BD9-B332-2C9C23D82EEC";

// The loader's side of the fake HostApi: the identity the DLL has, the detour record, the capability
// and the Python bridge's scripted answers.
struct BtsHost : FakeHost {
    ScriptedGame game;
    uint8_t      guid[16] = {};
    uint32_t     age = 1;
    CivmlStatus  identity_status = CIVML_OK;
    char        capability[64] = {};
    uint32_t    capability_sets = 0;
    uint32_t    capability_withdraws = 0;

    explicit BtsHost(const char* guid_text = kGogGuid) {
        stored_bytes(guid_text, guid);
        api.moddll_identity = &BtsHost::identity_fn;
        api.capability_set = &BtsHost::set_fn;
        api.capability_withdraw = &BtsHost::withdraw_fn;
        api.mapscript_call = &BtsHost::call_fn;
        api.map_info = &BtsHost::info_fn;
        api.session_gate = &BtsHost::gate_fn;
        mod_kind = CIVML_MOD_BASE;   // the unmodded game: what this adapter is for (CEF-003 item 5); the gate tests set others
        mod_name = "base";
        detour_status = CIVML_OK;
        game.declare(0, 63);
        bts_latitude::g_row_offset = 0;
        bts_latitude::g_original = nullptr;
        g_original_latitude_calls = 0;
    }

    static BtsHost* of(CivmlModule* m) { return static_cast<BtsHost*>(reinterpret_cast<FakeHost*>(m)); }

    // What the loader does when everything is in place: hand the detour's original back, then deliver `gamedll-ready`, where the
    // module announces the capability (the loader arms the map watch just before it).
    void settle() {
        settle_detour();
        CivmlPhaseInfo info = {};
        info.struct_size = sizeof info;
        info.phase = CIVML_PHASE_GAMEDLL_READY;
        info.context = CIVML_CTX_C;
        (void)module_on_phase(handle(), &info);
    }
    void settle_detour() {
        if (detour_calls > 0 && detour_originals[0] != nullptr) {
            *detour_originals[0] = reinterpret_cast<void*>(fake_original_latitude);
        }
    }
    // The exe's three map calls as the loader's map watch delivers them to the registered handler (fakehost.h map_event).
    void exe_init(void* data) {
        map_event(CIVML_MAP_EV_INIT_BEGIN, data != nullptr);
        map_event(CIVML_MAP_EV_INIT_END, data != nullptr);
    }
    void exe_reset(void* data) { map_event(CIVML_MAP_EV_RESET, data != nullptr); }
    void exe_setup() { map_event(CIVML_MAP_EV_READY); }

    static CivmlStatus CIVML_CDECL identity_fn(CivmlModule* self, CivmlModDllIdentity* out) {
        BtsHost* h = of(self);
        if (h->identity_status != CIVML_OK) {
            return h->identity_status;
        }
        memcpy(out->guid, h->guid, 16);
        out->age = h->age;
        out->identified = 1;
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL set_fn(CivmlModule* self, const char* id, uint32_t flags, int32_t) {
        BtsHost* h = of(self);
        ++h->capability_sets;
        if (flags != 0) {
            return CIVML_ERR_ARGUMENT;
        }
        strncpy(h->capability, id, sizeof h->capability - 1);
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL withdraw_fn(CivmlModule* self, const char* id) {
        BtsHost* h = of(self);
        ++h->capability_withdraws;
        if (id != nullptr && strcmp(id, h->capability) != 0) {
            return CIVML_ERR_NOT_FOUND;
        }
        h->capability[0] = '\0';
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL call_fn(CivmlModule* self, const char* fn, int32_t* r) {
        int32_t out = 0;
        const CivmlStatus s = ScriptedGame::call_fn(&of(self)->game, fn, &out);
        *r = out;
        return s;
    }
    static CivmlStatus CIVML_CDECL gate_fn(CivmlModule* self, uint32_t* verdict, uint32_t*) {
        return ScriptedGame::gate_fn(&of(self)->game, verdict);
    }
    static CivmlStatus CIVML_CDECL info_fn(CivmlModule* self, CivmlMapInfo* out) {
        return ScriptedGame::map_info_fn(&of(self)->game, out);
    }
};

// A fake plot object: a 16-byte block with the row, a signed 16-bit field, at byte 6 (and a column at 4).
struct FakePlot {
    uint8_t bytes[16];
    explicit FakePlot(int16_t row, uint32_t at = 6) : bytes() {
        memcpy(bytes + at, &row, sizeof row);
    }
};

int32_t ask(int16_t row) {
    FakePlot p(row);
    return bts_latitude::latitude_replacement(p.bytes);
}

// The stock formula over a band, written out here from the doc (docs/latitude-stock-bts.md), not taken from the library:
// the position inside the band, the whole-percent step, then the degrees interpolated and made absolute, every division
// truncating.
int32_t expected_degrees(int32_t row, int32_t bottom_row, int32_t top_row, int32_t bottom_lat, int32_t top_lat) {
    const int32_t clamped = row < bottom_row ? bottom_row : (row > top_row ? top_row : row);
    const int32_t pos = clamped - bottom_row;
    const int32_t rows = top_row - bottom_row + 1;
    const int32_t pct = pos * 100 / rows;
    const int32_t v = bottom_lat + pct * (top_lat - bottom_lat) / 100;
    return v < 0 ? -v : v;
}

// ---------------------------------------------------------------- the descriptor

void test_the_descriptor() {
    const CivmlModuleDescriptor* d = module_describe();
    TK_CHECK(d != nullptr);
    TK_CHECK(strcmp(d->name, "bts-latitude") == 0);
    TK_CHECK_EQ(d->struct_size, static_cast<uint32_t>(sizeof(CivmlModuleDescriptor)));
    TK_CHECK_EQ(d->target_kind, CIVML_TARGET_MOD_DLL);
    TK_CHECK_EQ(d->effect, CIVML_EFFECT_GAMESTATE);   // CEF-002 item 5: it changes a rule
    TK_CHECK_EQ(d->state, CIVML_STATE_DERIVED);
    TK_CHECK_EQ(d->needs, CIVML_NEEDS_GAMEDLL_READY | CIVML_NEEDS_SESSION_GATE);   // hashed window: no PDB map; the gate bit (CEF-002 item 3)
    TK_CHECK_EQ(d->abi_required, 0x00010003u);   // ABI 1.3: the library registers with the map watch (SDK-001 11.8; mod_folder is 1.1), spelled out
    TK_CHECK(d->mod_scope == &bts_latitude::kScope);
    TK_CHECK_EQ(d->mod_scope->count, 2u);
}

// ---------------------------------------------------------------- the identity gate and the one detour

CivmlStatus deliver_ready(BtsHost& h);   // below

void check_runs(const char* guid_text, const char* label) {
    BtsHost h(guid_text);
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 0u);
    TK_CHECK_EQ(h.detour_calls, 1u);   // the ONE latitude detour (FIX-002 item 2)
    const CivmlSite& s = h.detour_sites[0];
    TK_CHECK_EQ(s.image, CIVML_IMAGE_MOD_DLL);
    TK_CHECK_EQ(s.kind, CIVML_SITE_WINDOW);
    TK_CHECK_EQ(s.offset, 0u);
    TK_CHECK(s.export_name == nullptr && s.symbol == nullptr);
    const CivmlWindow* want = civml_sig_find(label, "latitude");
    TK_CHECK(want != nullptr);
    TK_CHECK(s.window == want);   // the table's own window for this build
    TK_CHECK_EQ(want->length, 64u);
    TK_CHECK_EQ(want->rva, 0x0017EAC0u);
    TK_CHECK(h.detour_replacements[0] == reinterpret_cast<void*>(&bts_latitude::latitude_replacement));
    TK_CHECK(h.detour_originals[0] == &bts_latitude::g_original);
    TK_CHECK_EQ(bts_latitude::g_row_offset, 6u);
    TK_CHECK_EQ(h.map_watch_calls, 1u);
    TK_CHECK_EQ(h.capability_sets, 0u);   // announced at gamedll-ready, not in module_init
    TK_CHECK_EQ(deliver_ready(h), CIVML_OK);
    TK_CHECK_EQ(h.map_state_calls, 1u);   // after asking whether the watch is ON
    TK_CHECK(strcmp(h.capability, "latitude-rows/1") == 0);
    module_shutdown(h.handle());
    TK_CHECK_EQ(h.capability[0], '\0');   // the capability goes with the module
}

void test_a_gog_identity_places_the_one_detour_and_announces() {
    check_runs(kGogGuid, "bts-gog-4a0c246c");
}
void test_a_steam_identity_places_the_one_detour_and_announces() {
    check_runs(kSteamGuid, "bts-steam-53674f83");
}

// The loader's `gamedll-ready` delivery (the capability is announced there).
CivmlStatus deliver_ready(BtsHost& h) {
    CivmlPhaseInfo info = {};
    info.struct_size = sizeof info;
    info.phase = CIVML_PHASE_GAMEDLL_READY;
    info.context = CIVML_CTX_C;
    return module_on_phase(h.handle(), &info);
}

void check_refused(BtsHost& h, const char* reason, CivmlStatus want = CIVML_OK) {
    const CivmlStatus s = module_init(h.handle(), &h.api);
    TK_CHECK_EQ(s, want);   // CIVML_OK: nothing was registered, and the fake loader accepted the request
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK(strcmp(h.disable_reason, reason) == 0);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);   // one line
    TK_CHECK_EQ(h.capability_sets, 0u);            // nothing announced
    TK_CHECK_EQ(h.capability[0], '\0');
}

// ---------------------------------------------------------------- the active mod (SDK-001 11.8, SDK-004 item 4, CEF-003 item 5)

// Only the unmodded game is supported (the sidecar's `mods=base`): on any mod and on an active mod the host cannot name, the adapter
// applies nothing and asks to be disabled with `mod-not-supported`, before it registers or reads anything else.
void check_mod_refused(BtsHost& h, const char* said) {
    check_refused(h, "mod-not-supported");
    TK_CHECK_EQ(h.mod_folder_calls, 1u);
    TK_CHECK(h.logged(said));
    TK_CHECK_EQ(h.detour_calls + h.map_watch_calls + h.hook_calls, 0u);
    TK_CHECK_EQ(h.host_info_calls + h.option_reads + h.export_calls + h.verify_calls, 0u);
}

void test_the_unmodded_game_behaves_as_before() {
    BtsHost h;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.mod_folder_calls, 1u);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.detour_calls, 1u);
}

void test_a_mod_stands_the_adapter_down() {
    BtsHost c2c;
    c2c.mod_kind = CIVML_MOD_FOLDER;
    c2c.mod_name = "Caveman2Cosmos";
    check_mod_refused(c2c, "active-mod=folder name=Caveman2Cosmos");
    BtsHost other;
    other.mod_kind = CIVML_MOD_FOLDER;
    other.mod_name = "Other";
    check_mod_refused(other, "active-mod=folder name=Other");
    BtsHost word;   // a folder is never the word `base` (the host reports that as unknown); if one were reported it is a mod, not the game
    word.mod_kind = CIVML_MOD_FOLDER;
    word.mod_name = "Base";
    check_mod_refused(word, "active-mod=folder name=Base");
}

void test_an_unknown_or_unreadable_active_mod_stands_the_adapter_down() {
    BtsHost unknown;
    unknown.mod_kind = CIVML_MOD_UNKNOWN;
    unknown.mod_name = "";
    check_mod_refused(unknown, "active-mod=unknown");
    BtsHost odd;
    odd.mod_kind = 7;
    check_mod_refused(odd, "active-mod=unreadable");
    BtsHost failed;
    failed.mod_status = CIVML_ERR_PHASE;
    check_mod_refused(failed, "active-mod=unreadable status=");
    BtsHost nul;
    nul.api.mod_folder = nullptr;
    check_refused(nul, "mod-not-supported");
    BtsHost shorter;   // a table of ABI 1.0 (76 bytes) has no mod_folder: fail closed
    shorter.api.struct_size = static_cast<uint32_t>(offsetof(CivmlHostApi, mod_folder));
    check_refused(shorter, "mod-not-supported");
    TK_CHECK_EQ(shorter.mod_folder_calls, 0u);
}

void test_the_mod_is_checked_before_the_identity() {
    BtsHost h(kC2cGuid);   // a C2C game DLL on a mod: the reason is the mod, not build-not-supported
    h.mod_kind = CIVML_MOD_FOLDER;
    h.mod_name = "Caveman2Cosmos";
    check_mod_refused(h, "active-mod=folder name=Caveman2Cosmos");
}

void test_a_c2c_identity_is_refused_and_nothing_is_placed() {
    BtsHost h(kC2cGuid);
    check_refused(h, "build-not-supported");
    TK_CHECK_EQ(h.detour_calls, 0u);
    TK_CHECK_EQ(h.map_watch_calls, 0u);
}

void test_another_age_or_guid_is_refused() {
    BtsHost a(kGogGuid);
    a.age = 2;
    check_refused(a, "build-not-supported");
    TK_CHECK_EQ(a.detour_calls + a.map_watch_calls, 0u);
    BtsHost b(kSteamGuid);
    b.guid[0] ^= 0x10;
    check_refused(b, "build-not-supported");
    TK_CHECK_EQ(b.detour_calls + b.map_watch_calls, 0u);
}

void test_an_unreadable_identity_is_refused() {
    BtsHost h;
    h.identity_status = CIVML_ERR_NOT_FOUND;
    check_refused(h, "mod-dll-identity-unreadable");
    TK_CHECK_EQ(h.detour_calls + h.map_watch_calls, 0u);
    BtsHost n;
    n.api.moddll_identity = nullptr;
    check_refused(n, "mod-dll-identity-unreadable");
    BtsHost s;
    s.api.struct_size = static_cast<uint32_t>(offsetof(CivmlHostApi, moddll_identity));   // a table too short to hold it
    // Such a table holds neither `mod_folder` (the module cannot read the active mod and fails closed) nor request_disable:
    // self_disable reports it, and a failing return disables the module.
    TK_CHECK_EQ(module_init(s.handle(), &s.api), CIVML_ERR_UNSUPPORTED);
    TK_CHECK_EQ(s.detour_calls + s.map_watch_calls + s.capability_sets, 0u);
}

void test_a_missing_python_bridge_is_refused_before_anything_is_placed() {
    BtsHost h;
    h.drop_functions_from(offsetof(CivmlHostApi, capability_set));   // a core without `capability_set` and what follows: no bridge at all
    check_refused(h, "python-bridge-absent");
    TK_CHECK_EQ(h.detour_calls + h.map_watch_calls, 0u);
}

void test_a_table_without_the_session_gate_is_refused_before_anything_is_placed() {
    BtsHost h;
    h.drop_functions_from(offsetof(CivmlHostApi, session_gate));   // a core without `session_gate` and what follows: the bridge, no gate
    check_refused(h, "python-bridge-absent");
    TK_CHECK_EQ(h.detour_calls + h.map_watch_calls, 0u);
    BtsHost n;
    n.api.session_gate = nullptr;
    check_refused(n, "python-bridge-absent");
    TK_CHECK_EQ(n.detour_calls + n.map_watch_calls, 0u);
}

void test_each_missing_bridge_function_is_refused_before_anything_is_placed() {
    for (uint32_t which = 0; which < 7; ++which) {
        BtsHost h;
        switch (which) {
        case 0: h.api.map_watch = nullptr; break;
        case 1: h.api.capability_set = nullptr; break;
        case 2: h.api.capability_withdraw = nullptr; break;
        case 3: h.api.mapscript_call = nullptr; break;
        case 4: h.api.map_info = nullptr; break;
        case 5: h.api.map_state = nullptr; break;
        default: h.api.session_gate = nullptr; break;
        }
        check_refused(h, "python-bridge-absent");
        TK_CHECK_EQ(h.detour_calls + h.map_watch_calls, 0u);
    }
}

void test_a_refused_detour_disables_and_registers_nothing() {
    BtsHost h;
    h.detour_status = CIVML_ERR_MISMATCH;   // the loader's answer to a window that does not verify
    check_refused(h, "detour-refused");
    TK_CHECK_EQ(h.detour_calls, 1u);
    TK_CHECK_EQ(h.map_watch_calls, 0u);
}

void test_a_refused_map_watch_registration_disables_and_announces_nothing() {
    BtsHost h;
    h.map_watch_status = CIVML_ERR_PHASE;
    check_refused(h, "map-watch-refused", CIVML_ERR_PHASE);   // the detour is registered by then: only a failure keeps it out
    TK_CHECK_EQ(h.detour_calls, 1u);   // the detour was registered; the loader reverts it with the module
    TK_CHECK_EQ(deliver_ready(h), CIVML_OK);
    TK_CHECK_EQ(h.capability_sets, 0u);
}

void test_a_watch_that_is_not_on_withholds_the_capability_and_passes_through() {
    BtsHost h;
    h.map_watch_state = CIVML_MAPWATCH_PENDING;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    h.settle();   // delivers gamedll-ready
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.capability_sets, 0u);
    TK_CHECK(h.logged("latitude-rows map-watch=pending capability=withheld treated=pass-through"));
    h.exe_init(nullptr);
    h.exe_setup();
    TK_CHECK_EQ(h.game.calls(), 0u);
    module_shutdown(h.handle());
}

// ---------------------------------------------------------------- the replacement

void test_the_replacement_reads_the_row_at_the_offset_and_answers_the_stock_formula() {
    BtsHost h;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    h.settle();
    // Before any read: the cache is "whole grid", so the original answers, unchanged.
    TK_CHECK_EQ(ask(10), kOriginalAnswer);
    TK_CHECK_EQ(g_original_latitude_calls, 1u);
    // A new map: the rows are read when the exe's init returns (band 0..63 on a 96x136 map, latitudes 90 and -90).
    h.exe_init(nullptr);
    TK_CHECK(latitude::process_core().cache.has_band);
    g_original_latitude_calls = 0;
    // Spot values worked by hand from the doc: pct = pos * 100 / 64, degrees = abs(-90 + pct * 180 / 100).
    TK_CHECK_EQ(ask(0), 90);    // the band's bottom row: the bottom latitude
    TK_CHECK_EQ(ask(10), 63);   // pct 15, step 27
    TK_CHECK_EQ(ask(32), 0);    // pct 50: the equator
    TK_CHECK_EQ(ask(63), 86);   // pct 98, step 176: stock's top row never reaches the pole (the divisor is the full band)
    // Rows outside the band take the nearest end row's value.
    TK_CHECK_EQ(ask(64), 86);
    TK_CHECK_EQ(ask(135), 86);
    TK_CHECK_EQ(ask(-1), 90);   // a negative row (a signed 16-bit field) is clamped, not wrapped
    TK_CHECK_EQ(g_original_latitude_calls, 0u);
    // Every row of the band against the independent formula.
    for (int32_t row = -3; row < 140; ++row) {
        TK_CHECK_EQ(ask(static_cast<int16_t>(row)), expected_degrees(row, 0, 63, -90, 90));
    }
    TK_CHECK_EQ(g_original_latitude_calls, 0u);
    module_shutdown(h.handle());
}

// The session gate (FIX-002 item 8): inert means pass-through to the original function for every row, no row read.
void test_an_inert_verdict_passes_every_row_through_to_the_original_and_reads_nothing() {
    BtsHost h;
    h.game.gate_verdict = CIVML_GATE_INERT;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    h.settle();
    h.exe_init(nullptr);   // a new map of a network game
    h.exe_setup();
    TK_CHECK_EQ(h.game.gate_calls, 1u);
    TK_CHECK_EQ(h.game.calls(), 0u);   // no map_info, no row function
    TK_CHECK(!latitude::process_core().cache.has_band);
    g_original_latitude_calls = 0;
    uint32_t asked = 0;
    for (int32_t row = -3; row < 140; ++row) {
        TK_CHECK_EQ(ask(static_cast<int16_t>(row)), kOriginalAnswer);   // stock latitudes
        ++asked;
    }
    TK_CHECK_EQ(g_original_latitude_calls, asked);
    // A warm load of a network game (the teardown, then the load's setupGraphical): the same.
    h.exe_reset(&h);
    h.exe_setup();
    TK_CHECK_EQ(h.game.gate_calls, 2u);
    TK_CHECK_EQ(h.game.calls(), 0u);
    TK_CHECK_EQ(ask(31), kOriginalAnswer);
    TK_CHECK(h.logged("latitude-rows inert origin=new-map"));
    TK_CHECK(h.logged("latitude-rows inert origin=load"));
    module_shutdown(h.handle());
}

// A cold load (launched straight into Load Game): the exe's first map call is the load's setupGraphical, with no init
// and no reset before it. Active: the band is read and served. Network (inert): asked, nothing read, stock answers, and
// the inert line logged.
void test_a_cold_load_asks_the_gate_at_its_setup_graphical() {
    {
        BtsHost h;
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        h.settle();
        h.exe_setup();
        TK_CHECK_EQ(h.game.gate_calls, 1u);
        TK_CHECK(h.game.info_calls >= 1u);
        TK_CHECK(h.logged("latitude-rows read origin=load outcome=band rows=0..63"));
        g_original_latitude_calls = 0;
        TK_CHECK_EQ(ask(32), 0);
        TK_CHECK_EQ(ask(40), expected_degrees(40, 0, 63, -90, 90));
        TK_CHECK_EQ(g_original_latitude_calls, 0u);
        module_shutdown(h.handle());
    }
    {
        BtsHost h;
        h.game.gate_verdict = CIVML_GATE_INERT;
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        h.settle();
        h.exe_setup();
        TK_CHECK_EQ(h.game.gate_calls, 1u);
        TK_CHECK_EQ(h.game.calls(), 0u);   // no map_info, no row function
        TK_CHECK(h.logged("latitude-rows inert origin=load pending-lookups=0"));
        TK_CHECK(!h.logged("read origin=load"));
        g_original_latitude_calls = 0;
        TK_CHECK_EQ(ask(0), kOriginalAnswer);   // stock latitudes
        TK_CHECK_EQ(ask(31), kOriginalAnswer);
        TK_CHECK_EQ(ask(63), kOriginalAnswer);
        TK_CHECK_EQ(g_original_latitude_calls, 3u);
        module_shutdown(h.handle());
    }
}

void test_an_active_verdict_gives_the_band_and_the_gate_is_asked_once_per_game() {
    BtsHost h;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    h.settle();
    h.exe_init(nullptr);
    h.exe_setup();
    TK_CHECK_EQ(h.game.gate_calls, 1u);
    g_original_latitude_calls = 0;
    TK_CHECK_EQ(ask(32), 0);
    TK_CHECK_EQ(g_original_latitude_calls, 0u);
    TK_CHECK_EQ(h.game.gate_calls, 1u);   // the detour does not ask
    h.game.gate_verdict = CIVML_GATE_INERT;   // the next game
    h.exe_init(nullptr);
    TK_CHECK_EQ(ask(32), kOriginalAnswer);
    module_shutdown(h.handle());
}

// The row is read at the build's offset and nowhere else: a plot whose row sits at another byte reads as row 0.
void test_the_row_is_read_at_the_recorded_offset_only() {
    BtsHost h;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    h.settle();
    h.exe_init(nullptr);
    FakePlot at_six(40, 6);
    TK_CHECK_EQ(bts_latitude::latitude_replacement(at_six.bytes), expected_degrees(40, 0, 63, -90, 90));
    FakePlot at_four(40, 4);   // the column's place: not the row
    TK_CHECK_EQ(bts_latitude::latitude_replacement(at_four.bytes), expected_degrees(0, 0, 63, -90, 90));
    module_shutdown(h.handle());
}

void test_whole_grid_and_wrapped_maps_and_a_null_plot_pass_through() {
    // No rows declared: whole grid, the original answers.
    BtsHost whole;
    whole.game.declare(-1, -1);
    TK_CHECK_EQ(module_init(whole.handle(), &whole.api), CIVML_OK);
    whole.settle();
    whole.exe_init(nullptr);
    TK_CHECK_EQ(ask(10), kOriginalAnswer);
    module_shutdown(whole.handle());

    // A map that wraps in Y (toroidal or tilted axis) ignores the rows: the original answers, unchanged.
    BtsHost wrapped;
    wrapped.game.info.wrap_y = 1;
    TK_CHECK_EQ(module_init(wrapped.handle(), &wrapped.api), CIVML_OK);
    wrapped.settle();
    wrapped.exe_init(nullptr);
    g_original_latitude_calls = 0;
    TK_CHECK_EQ(ask(10), kOriginalAnswer);
    TK_CHECK_EQ(g_original_latitude_calls, 1u);
    module_shutdown(wrapped.handle());

    // A null plot is never dereferenced.
    BtsHost nul;
    TK_CHECK_EQ(module_init(nul.handle(), &nul.api), CIVML_OK);
    nul.settle();
    nul.exe_init(nullptr);
    TK_CHECK_EQ(bts_latitude::latitude_replacement(nullptr), kOriginalAnswer);
    module_shutdown(nul.handle());
}

// A band that does not fit the map is the library's refusal: the original answers.
void test_an_invalid_pair_leaves_the_original() {
    BtsHost h;
    h.game.declare(10, 200);   // top beyond the 136 rows
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    h.settle();
    h.exe_init(nullptr);
    TK_CHECK_EQ(ask(20), kOriginalAnswer);
    module_shutdown(h.handle());
}

// The cache is the "whole grid" it is cleared to, in every field (a clear that forgets one field leaves a stale value).
void check_cache_is_cleared() {
    const latitude::Core& core = latitude::process_core();
    TK_CHECK(!core.cache.has_band);
    TK_CHECK_EQ(static_cast<uint32_t>(core.cache.outcome), 0u);
    TK_CHECK_EQ(core.cache.grid_width, 0);
    TK_CHECK_EQ(core.cache.grid_height, 0);
    TK_CHECK_EQ(core.cache.wrap_x, 0);
    TK_CHECK_EQ(core.cache.wrap_y, 0);
    TK_CHECK_EQ(core.cache.top_latitude, 0);
    TK_CHECK_EQ(core.cache.bottom_latitude, 0);
    TK_CHECK_EQ(core.cache.bottom_row, 0);
    TK_CHECK_EQ(core.cache.top_row, 0);
    TK_CHECK_EQ(core.pending_lookups, 0u);
    TK_CHECK(!core.active);
}

// A game after a banded one starts from "whole grid": whatever the new game is (a network game, a gate error, a start path
// that carries init data, a map with no declared rows, a map that wraps, a network load with no exe teardown before it),
// none of the last game's band, rows, latitudes or wrap flags survives, and the original answers every row.
void test_a_new_game_forgets_the_band_of_the_one_before() {
    enum Next : uint32_t {
        kInertNewMap, kGateErrorNewMap, kInertLoad, kInitWithData, kNoRowsDeclared, kWrappedMap, kInertLoadNoTeardown, kNextCount
    };
    for (uint32_t next = 0; next < kNextCount; ++next) {
        BtsHost h;
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        h.settle();
        h.exe_init(nullptr);   // the game before: an active new map with a band
        h.exe_setup();
        TK_CHECK(latitude::process_core().cache.has_band);
        TK_CHECK_EQ(ask(32), 0);
        int init_data = 0;
        switch (next) {
        case kInertNewMap:
            h.game.gate_verdict = CIVML_GATE_INERT;
            h.exe_init(nullptr);
            check_cache_is_cleared();
            break;
        case kGateErrorNewMap:
            h.game.gate_status = CIVML_ERR_LOADER_LOCK;
            h.exe_init(nullptr);
            check_cache_is_cleared();
            break;
        case kInertLoad:
            h.game.gate_verdict = CIVML_GATE_INERT;
            h.exe_reset(&init_data);
            check_cache_is_cleared();
            break;
        case kInitWithData:
            h.exe_init(&init_data);
            check_cache_is_cleared();
            break;
        case kNoRowsDeclared:
            h.game.declare(-1, -1);
            h.exe_init(nullptr);
            break;
        case kWrappedMap:
            h.game.info.wrap_y = 1;
            h.exe_init(nullptr);
            break;
        default:   // kInertLoadNoTeardown: the next exe call is the load's setupGraphical itself
            h.game.gate_verdict = CIVML_GATE_INERT;
            break;
        }
        h.exe_setup();
        TK_CHECK(!latitude::process_core().cache.has_band);
        if (next == kInertLoadNoTeardown || next == kInertLoad || next == kInitWithData) {
            check_cache_is_cleared();
        }
        g_original_latitude_calls = 0;
        uint32_t asked = 0;
        for (int32_t row = -3; row < 140; ++row) {
            TK_CHECK_EQ(ask(static_cast<int16_t>(row)), kOriginalAnswer);
            ++asked;
        }
        TK_CHECK_EQ(g_original_latitude_calls, asked);
        module_shutdown(h.handle());
    }
}

}  // namespace

int main() {
    TK_RUN(test_the_descriptor);
    TK_RUN(test_the_unmodded_game_behaves_as_before);
    TK_RUN(test_a_mod_stands_the_adapter_down);
    TK_RUN(test_an_unknown_or_unreadable_active_mod_stands_the_adapter_down);
    TK_RUN(test_the_mod_is_checked_before_the_identity);
    TK_RUN(test_a_gog_identity_places_the_one_detour_and_announces);
    TK_RUN(test_a_steam_identity_places_the_one_detour_and_announces);
    TK_RUN(test_a_c2c_identity_is_refused_and_nothing_is_placed);
    TK_RUN(test_another_age_or_guid_is_refused);
    TK_RUN(test_an_unreadable_identity_is_refused);
    TK_RUN(test_a_missing_python_bridge_is_refused_before_anything_is_placed);
    TK_RUN(test_a_table_without_the_session_gate_is_refused_before_anything_is_placed);
    TK_RUN(test_each_missing_bridge_function_is_refused_before_anything_is_placed);
    TK_RUN(test_a_refused_detour_disables_and_registers_nothing);
    TK_RUN(test_a_refused_map_watch_registration_disables_and_announces_nothing);
    TK_RUN(test_a_watch_that_is_not_on_withholds_the_capability_and_passes_through);
    TK_RUN(test_the_replacement_reads_the_row_at_the_offset_and_answers_the_stock_formula);
    TK_RUN(test_an_inert_verdict_passes_every_row_through_to_the_original_and_reads_nothing);
    TK_RUN(test_a_cold_load_asks_the_gate_at_its_setup_graphical);
    TK_RUN(test_an_active_verdict_gives_the_band_and_the_gate_is_asked_once_per_game);
    TK_RUN(test_the_row_is_read_at_the_recorded_offset_only);
    TK_RUN(test_whole_grid_and_wrapped_maps_and_a_null_plot_pass_through);
    TK_RUN(test_an_invalid_pair_leaves_the_original);
    TK_RUN(test_a_new_game_forgets_the_band_of_the_one_before);
    return tk_finish();
}

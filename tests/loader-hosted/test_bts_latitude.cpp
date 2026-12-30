// tests/loader-hosted/test_bts_latitude.cpp
//
// Purpose: the stock Beyond the Sword latitude adapter (adapters/bts/latitude/) run THROUGH THE LOADER'S OWN MODULE HOST
//          (civ4-mod-loader core/modhost.cpp), with a FAKE game DLL: the loader's synthetic exe and mod image
//          (tests/native/host_fixture.h), carrying the CodeView identity of each stock build in turn, and a hashed window
//          computed over the fake function's own bytes. The adapter's real exports and its real identity table (the two
//          shipped builds) are handed to the host as the shell hands it a loaded DLL. What is proved: the host matches the
//          DLL's identity against the adapter's set (a DLL that is not in it never starts the module: the Caveman2Cosmos
//          DLL's identity included, which is the FIX-002 acceptance that the stock adapter is disabled on a C2C DLL), the
//          window-site entry detour is verified and applied in the game DLL image, the loader's map watch (which the
//          library registers with) settles its own wrappers on the exe's three CvMap slots (map_slots.h), `latitude-rows/1` is announced only for a module that runs and goes when it is
//          disabled, and every refusal (a window that does not verify, the real published windows against a foreign
//          image) leaves the game DLL untouched and announces nothing. The signature lookup is this file's seam: the
//          fake function's window for the two shipped labels, or the real compiled-in table.
//          The session gate runs through the loader's REAL `session_gate` over a small fake Python (fake_python.h): single
//          player and hotseat active, a network or play-by-email game inert (no row read, no capability) unless
//          `multiplayer=on`, a game that cannot answer inert; the module loads without `multiplayer=on`.
//          Built only by `make test-loader-hosted` (mk/loader-hosted.mk), as its own binary: the two latitude adapters'
//          exports have one set of names.
// Authors: Matt Modene (@mattmodene)

#include <string.h>
#include <sys/mman.h>

#include "core/pybridge.h"
#include "fake_python.h"
#include "host_fixture.h"
#include "map_slots.h"
#include "lib/latitude/latitude.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "vendor/loader/sdk/civml_thiscall.h"

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);


namespace {

using namespace civ4ml;
using namespace hostfx;

constexpr uint32_t kFnRva = 0x1100;   // the fake latitude function, in the fixture's fake game DLL image
constexpr const char* kGogLabel = "bts-gog-4a0c246c";
constexpr const char* kSteamLabel = "bts-steam-53674f83";
constexpr const char* kGogGuid = "8263F97A-31C1-4907-BA88-7DF71FCA058B";
constexpr const char* kSteamGuid = "B13880FE-CB0D-40D9-B9A2-647A1E077283";
constexpr const char* kC2cGuid = "54ACA6CD-5547-4BD9-B332-2C9C23D82EEC";
constexpr uint32_t kStockAge = 1;

// The exe delay-imports the three CvMap exports, each followed by a filler import so that every slot of interest is
// 8-byte aligned on the 64-bit test host (the fixture's slots are 4 bytes apart; the host writes a whole pointer). The
// fake game DLL exports all five, sorted as the fixture's export table wants them.
const char* const kDelay[5] = {"?init@CvMap@@QAEXPAUCvMapInitData@@@Z", "PadA", "?reset@CvMap@@QAEXPAUCvMapInitData@@@Z", "PadB",
                               "?setupGraphical@CvMap@@QAEXXZ"};
const char* const kExportNames[5] = {"?init@CvMap@@QAEXPAUCvMapInitData@@@Z", "?reset@CvMap@@QAEXPAUCvMapInitData@@@Z",
                                     "?setupGraphical@CvMap@@QAEXXZ", "PadA", "PadB"};
constexpr uint32_t kExportOfSlot[3] = {0, 1, 2};      // the three exports' indices in kExportNames
constexpr uint32_t kSlotIndex[3] = {0, 2, 4};         // and their delay-import slots

WindowStore g_window;
enum class Lookup { Fake, Real };
Lookup g_lookup = Lookup::Fake;

const CivmlSigEntry* find_entry(const char* label, const char* name) {
    for (const CivmlSigEntry* e = civml_sig_table; e->build_label != nullptr; ++e) {
        if (strcmp(e->build_label, label) == 0 && strcmp(e->name, name) == 0) {
            return e;
        }
    }
    return nullptr;
}

}  // namespace

// The adapter's signature lookup seam: the fake function's window for the shipped labels, or the real compiled-in table.
extern "C" const CivmlWindow* civml_sig_find(const char* build_label, const char* name) {
    if (build_label == nullptr || name == nullptr) {
        return nullptr;
    }
    if (g_lookup == Lookup::Real) {
        const CivmlSigEntry* e = find_entry(build_label, name);
        return e != nullptr ? &e->window : nullptr;
    }
    if ((strcmp(build_label, kGogLabel) == 0 || strcmp(build_label, kSteamLabel) == 0) && strcmp(name, "latitude") == 0) {
        return &g_window.w;
    }
    return nullptr;
}

namespace {

uintptr_t* exe_slot(uint32_t which) {
    return reinterpret_cast<uintptr_t*>(&g_arena->exe.bytes[pebuild::kDelayIatRva + 4 * kSlotIndex[which]]);
}

uintptr_t thunk_addr() {
    return reinterpret_cast<uintptr_t>(&g_arena->exe.bytes[kThunkRva]);
}

struct Case {
    const char* guid = kGogGuid;
    uint32_t    age = kStockAge;
    bool        bad_hash = false;
    bool        multiplayer_on = false;  // the base section's `multiplayer=on`: consent for a network game (not needed to load)
    long        session = 1;             // what the fake game answers to session_kind(): 1 single, 2 network, 3 hotseat, 4 PBEM
    bool        python = true;           // the bridge is published (the exe's DLLPublishToPython returned)
    Lookup      lookup = Lookup::Fake;
    bool        old_table = false;       // a loader table with no Python bridge at all
    uint32_t    mod_kind = CIVML_MOD_BASE;     // the active mod the host reads from the command line (SDK-001 11.8 `mod_folder`)
    const char* mod_folder = "base";           // its name; the adapter supports the unmodded game only
    bool no_watch = false;                     // the loader refuses the map handler
};

// The images as the test built them, before the host ran (the three `ret` stubs the test writes after the start are applied
// to the copy too): a module that does not run leaves both byte-identical (CEF-003 item 5, no partial application).
uint8_t g_pristine_mod[sizeof(pebuild::Image::bytes)];
uint8_t g_pristine_exe[sizeof(pebuild::Image::bytes)];

void snapshot_pristine() {
    memcpy(g_pristine_mod, g_arena->mod.bytes, sizeof g_pristine_mod);
    memcpy(g_pristine_exe, g_arena->exe.bytes, sizeof g_pristine_exe);
}

// The fake game DLL's identity: the stored GUID bytes (made from the text by the loader's own converter, a route
// independent of the adapter's) and the age, written into the image's CodeView record.
void set_identity(const char* guid_text, uint32_t age) {
    const pebuild::GuidBytes g = pebuild::guid_from_text(guid_text);
    for (unsigned i = 0; i < 16; ++i) {
        g_arena->mod.bytes[pebuild::kCodeViewRva + 4 + i] = g.b[i];
    }
    pebuild::put32(&g_arena->mod, pebuild::kCodeViewRva + 20, age);
}

// One start: the adapter added, host_start, the game DLL mapped (context B) and its load returned (gamedll-ready, where the
// host matches the identity set and runs module_init).
Host* g_run_host = nullptr;   // the host the exe's map calls settle the slots against (map_slots.h)

// The loader refuses the map handler.
CivmlStatus CIVML_CDECL refuse_map_watch(CivmlModule*, CivmlMapEventFn, uint32_t) {
    return CIVML_ERR_CONFLICT;
}

Host* run(const Case& c) {
    g_env_mod_kind = c.mod_kind;
    g_env_mod_folder = c.mod_folder;
    Host* h = fresh_host(c.multiplayer_on ? parse_config("[bts-latitude]\nmultiplayer=on\n") : nullptr);
    g_run_host = h;
    reset_fakes();
    fakepy::reset();
    fakepy::g_py.session = c.session;
    h->env.python_lookup = fakepy::lookup;
    if (c.no_watch) {
        h->api.map_watch = refuse_map_watch;
    }
    if (c.old_table) {
        // a loader without the bridge: its functions are absent (the table keeps `mod_folder`, which the adapter needs first)
        memset(reinterpret_cast<uint8_t*>(&h->api) + offsetof(CivmlHostApi, capability_set), 0,
               offsetof(CivmlHostApi, mod_folder) - offsetof(CivmlHostApi, capability_set));
    }
    pebuild::set_delay_imports(&g_arena->exe, "CvGameCoreDLL.dll", kDelay, 5);
    pebuild::set_exports(&g_arena->mod, kExportNames, 5);
    for (uint32_t i = 0; i < 3; ++i) {
        *exe_slot(i) = thunk_addr();   // the exe's binding thunk, until the game DLL's export is resolved
    }
    prologue(&g_arena->mod.bytes[kFnRva]);
    for (uint32_t i = 16; i < kWindowLen; ++i) {
        g_arena->mod.bytes[kFnRva + i] = 0x90;
    }
    make_window(&g_window, g_arena->mod.bytes, kFnRva, c.bad_hash);   // rva: the image address of the fake function
    set_identity(c.guid, c.age);
    g_lookup = c.lookup;
    snapshot_pristine();
    HostModuleExports e = {module_describe, module_init, module_on_phase, module_shutdown};
    TK_CHECK(host_add_module(h, e, "bts-latitude.dll") == CIVML_OK);
    host_start(h);
    host_mod_loaded(h, mod_span(), true, nullptr, CIVML_LOCK_HELD_BY_SELF);
    host_library_loaded(h, mod_span(), true, nullptr, 0, false);
    // The originals the loader hands back are the fake game DLL's export entries: make the three of them a bare `ret`, so
    // the replacements can be called as the exe calls them.
    TK_CHECK_EQ(mprotect(g_arena, sizeof(Arena), PROT_READ | PROT_WRITE | PROT_EXEC), 0);
    for (uint32_t i = 0; i < 3; ++i) {
        g_arena->mod.bytes[0x1000 + 0x10 * kExportOfSlot[i]] = 0xC3;
        g_pristine_mod[0x1000 + 0x10 * kExportOfSlot[i]] = 0xC3;
    }
    if (c.python) {
        host_python_returned(h);   // publishes the bridge, then python-ready
    }
    return h;
}

// The exe's calls into the map, through its delay-import slots (map_slots.h), as the loader's map watch sees and classifies
// them (FIX-002 item 4); the first call resolves the slots, as the exe's delay-load helper does:
// - a new map: init with no init data, then setupGraphical (init-begin, init-end, ready origin=new-map);
// - a load: setupGraphical alone (ready origin=load: the save's own reset and read run inside the game DLL);
// - the teardown of the game in force (quit to the menu, or leaving it to load another save): reset with init data.
// A cold load is exe_load() as the first map call of the process; a warm load is exe_teardown() then exe_load().
void exe_init() {
    map_slots::map_settle(g_run_host);
    map_slots::call_init(nullptr);
}
void exe_setup() {
    map_slots::map_settle(g_run_host);
    map_slots::call_setup();
}
void exe_new_map() {
    exe_init();
    exe_setup();
}
void exe_load() {
    exe_setup();
}
void exe_teardown() {
    int init_data = 0;
    map_slots::map_settle(g_run_host);
    map_slots::call_reset(&init_data);
}
bool live(Host* h) {
    return bridge_capability_live(h, civ4cef::latitude::kCapabilityId);
}

void check_untouched_and_silent(Host* h) {
    TK_CHECK_EQ(g_arena->mod.bytes[kFnRva], 0x55u);   // the fake function's own first byte: no entry jump
    for (uint32_t i = 0; i < 3; ++i) {
        TK_CHECK_EQ(*exe_slot(i), thunk_addr());       // nothing settled over a slot: no running module asked for the map watch
    }
    TK_CHECK(!bridge_capability_live(h, civ4cef::latitude::kCapabilityId));
    TK_CHECK_EQ(bridge_capability_count(h, nullptr), 0u);
    // No partial application anywhere: both images are byte-identical to what the test built (CEF-003 item 5).
    TK_CHECK(memcmp(g_pristine_mod, g_arena->mod.bytes, sizeof g_pristine_mod) == 0);
    TK_CHECK(memcmp(g_pristine_exe, g_arena->exe.bytes, sizeof g_pristine_exe) == 0);
    TK_CHECK(!log_has("applied plan=mod-dll"));
}

void check_runs(const char* guid) {
    Case c;
    c.guid = guid;
    Host* h = run(c);
    if (!log_has("module=bts-latitude applied plan=mod-dll")) {
        fprintf(stderr, "  log:\n%s", g_log);   // the host's own account of why not
    }
    TK_CHECK(log_has("module=bts-latitude applied plan=mod-dll"));
    TK_CHECK_EQ(g_arena->mod.bytes[kFnRva], 0xE9u);    // the entry jump, at the window the table gave
    TK_CHECK_EQ(g_arena->mod.bytes[0x1000], 0xC3u);    // the export entries around it are untouched (the test's `ret` stub)
    const CivmlModule* m = host_module(h, "bts-latitude");
    TK_CHECK(m != nullptr && m->state == HostModState::Running);
    TK_CHECK_EQ(log_count("module=bts-latitude disabled"), 0u);
    TK_CHECK(!live(h));   // announced, and hidden by the loader until the module's first gate call of a game
    TK_CHECK_EQ(bridge_capability_count(h, m), 1u);
    TK_CHECK(!log_has("needs-multiplayer-on"));   // it loads without `multiplayer=on`
    TK_CHECK(!log_has("without session-gate"));
    // The library registered with the loader's map watch, which the loader armed at gamedll-ready; once the exe resolves each
    // slot to the game DLL's export, the next safe point puts the loader's wrapper there (not anything of the module's).
    TK_CHECK(log_has("phase=map-watch interposing"));
    map_slots::map_settle(h);
    TK_CHECK(map_slots::map_wrapped());
    TK_CHECK_EQ(log_count("module=bts-latitude disabled"), 0u);
}

void test_a_gog_identity_runs_applies_the_detour_and_announces() {
    check_runs(kGogGuid);
}

void test_a_steam_identity_runs_applies_the_detour_and_announces() {
    check_runs(kSteamGuid);
}

// CEF-002 items 3 and 5: the adapter declares the session gate, so no `multiplayer=on` is needed to load it.
void test_it_loads_without_multiplayer_on_and_its_capability_waits_for_the_gate() {
    Host* h = run(Case());
    TK_CHECK(log_has("module=bts-latitude applied plan=mod-dll"));
    TK_CHECK(!log_has("needs-multiplayer-on"));
    TK_CHECK(!live(h));
    TK_CHECK_EQ(fakepy::g_py.session_calls, 0u);
}

// ---- the session gate through the loader's real session_gate -----------------------------------------------------------

void test_single_player_is_active_at_a_new_map_and_a_load() {
    Host* h = run(Case());
    exe_new_map();
    TK_CHECK(log_has("session: kind=single"));
    TK_CHECK(log_has("module=bts-latitude gate verdict=active kind=single multiplayer=off"));
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);   // once for the new map
    TK_CHECK(live(h));
    TK_CHECK(civ4cef::latitude::process_core().cache.has_band);
    int32_t v = 0;
    TK_CHECK(civ4cef::latitude::lookup(0, &v));
    TK_CHECK_EQ(v, 90);   // the stock percent-degrees formula at the band's bottom row: |-90|
    TK_CHECK(fakepy::g_py.info_calls >= 1u && fakepy::g_py.script_calls >= 2u);
    exe_teardown();   // quit to the menu: nothing asked, nothing read, stock latitudes until the next game
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);
    TK_CHECK(!civ4cef::latitude::lookup(0, &v));
    exe_load();       // a warm load
    TK_CHECK_EQ(fakepy::g_py.session_calls, 2u);   // a load asks at setupGraphical
    TK_CHECK(log_has("module=bts-latitude latitude-rows read origin=load outcome=band"));
    TK_CHECK(live(h));
    TK_CHECK(civ4cef::latitude::lookup(0, &v));
    TK_CHECK(!log_has("kind=unknown"));
    TK_CHECK(!log_has("multiplayer=on every player"));
}

// A cold load: launched straight into Load Game, the exe's first map call is the load's setupGraphical (latitude session sitting 1,
// L3). It is read through the loader's real session gate and Python bridge.
void test_a_cold_load_reads_through_the_real_gate_and_bridge() {
    Host* h = run(Case());
    TK_CHECK_EQ(fakepy::g_py.session_calls, 0u);
    exe_load();
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);
    TK_CHECK(log_has("module=bts-latitude gate verdict=active kind=single multiplayer=off"));
    TK_CHECK(log_has("module=bts-latitude latitude-rows read origin=load outcome=band"));
    TK_CHECK(log_has("pending-lookups=0"));
    TK_CHECK(fakepy::g_py.info_calls >= 1u && fakepy::g_py.script_calls >= 2u);
    TK_CHECK(live(h));
    TK_CHECK(civ4cef::latitude::process_core().cache.has_band);
    int32_t v = 0;
    TK_CHECK(civ4cef::latitude::lookup(0, &v));
    TK_CHECK_EQ(v, 90);   // the stock percent-degrees formula at the band's bottom row: |-90|
}

void test_the_gate_is_asked_in_the_init_pre_call_and_its_verdict_reused() {
    // FIX-002 item 4 and the owner's timing rule: the verdict is read before CvMap::init runs, so every map-script hook of
    // the game sees it; the init post-call and setupGraphical-post reuse it. The original init here is a bare `ret`, so
    // what is observable is that one call of the replacement asked once, and that the later steps ask nothing.
    Host* h = run(Case());
    TK_CHECK_EQ(fakepy::g_py.session_calls, 0u);
    exe_init();
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);
    TK_CHECK(log_has("bts-latitude gate verdict=active kind=single"));
    TK_CHECK(live(h));
    exe_setup();
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);   // reused at the check read and at setupGraphical-post
    int32_t v = 0;
    TK_CHECK(civ4cef::latitude::lookup(31, &v));
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);   // and by the detour
}

void test_hotseat_counts_as_single_player() {
    Case c;
    c.session = 3;
    Host* h = run(c);
    exe_new_map();
    TK_CHECK(log_has("module=bts-latitude gate verdict=active kind=hotseat multiplayer=off"));
    TK_CHECK(live(h));
    TK_CHECK(civ4cef::latitude::process_core().cache.has_band);
}

void check_inert(Host* h, const char* kind_word) {
    char want[96];
    snprintf(want, sizeof want, "gate verdict=inert kind=%s", kind_word);
    TK_CHECK(log_has(want));
    TK_CHECK(!live(h));                                     // the loader hides the capability while the module is inert
    TK_CHECK(!civ4cef::latitude::process_core().cache.has_band);
    int32_t v = 777;
    for (int32_t row = 0; row < 136; ++row) {
        TK_CHECK(!civ4cef::latitude::lookup(row, &v));      // the detour passes every row to the original: stock latitudes
    }
    TK_CHECK_EQ(v, 777);
    TK_CHECK_EQ(fakepy::g_py.info_calls, 0u);               // no map read, no row function asked
    TK_CHECK_EQ(fakepy::g_py.script_calls, 0u);
}

void test_a_network_game_without_consent_is_inert_at_a_new_map_and_a_load() {
    Case c;
    c.session = 2;
    Host* h = run(c);
    exe_new_map();
    TK_CHECK(log_has("session: kind=network"));
    check_inert(h, "network");
    TK_CHECK(!log_has("multiplayer=on every player"));
    TK_CHECK(log_has("module=bts-latitude latitude-rows inert origin=new-map pending-lookups=0"));
    exe_teardown();   // a warm load of a network game: the same
    exe_load();
    check_inert(h, "network");
    TK_CHECK_EQ(fakepy::g_py.session_calls, 2u);
    TK_CHECK(log_has("module=bts-latitude latitude-rows inert origin=load"));
}

// A cold network load without consent: asked, inert, nothing read, and the core's inert line is in the log (MP-3).
void test_a_cold_network_load_is_inert_and_logs_the_inert_line() {
    Case c;
    c.session = 2;
    Host* h = run(c);
    exe_load();
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);
    check_inert(h, "network");
    TK_CHECK(log_has("module=bts-latitude latitude-rows inert origin=load pending-lookups=0"));
    TK_CHECK(!log_has("latitude-rows read origin=load"));
}

void test_a_play_by_email_game_counts_as_network() {
    Case c;
    c.session = 4;
    Host* h = run(c);
    exe_new_map();
    check_inert(h, "pbem");
}

void test_a_network_game_with_consent_is_active_with_a_warning() {
    Case c;
    c.session = 2;
    c.multiplayer_on = true;
    Host* h = run(c);
    exe_new_map();
    TK_CHECK(log_has("module=bts-latitude gate verdict=active kind=network multiplayer=on"));
    TK_CHECK(log_has("multiplayer=on every player must run the same module and configuration"));
    TK_CHECK(live(h));
    TK_CHECK(civ4cef::latitude::process_core().cache.has_band);
}

void test_a_game_that_cannot_answer_is_unknown_and_follows_consent() {
    Case c;
    c.python = false;   // the bridge is not published: the game cannot answer
    Host* h = run(c);
    exe_new_map();
    TK_CHECK(log_has("kind=unknown reason=not-ready"));
    check_inert(h, "unknown");
    Case b;
    b.session = 9;      // a bad answer
    Host* h2 = run(b);
    exe_new_map();
    TK_CHECK(log_has("kind=unknown reason=bad-result"));
    check_inert(h2, "unknown");
    Case k;
    k.session = 9;
    k.multiplayer_on = true;
    Host* h3 = run(k);
    exe_new_map();
    TK_CHECK(log_has("module=bts-latitude gate verdict=active kind=unknown multiplayer=on"));
    TK_CHECK(live(h3));
}

// The stock game's own Python start-up makes no codec lookup: the codec package is first imported after the new map's
// generation (latitude session sitting 2, step P1, 2026-12-03). The loader's bridge is ready on the exe's entry-point module
// `CvAppInterface` (SDK-003 item 11 in civ4-mod-loader), so the gate and the generation read run.
void test_a_stock_new_game_reads_when_only_the_entry_module_is_imported() {
    Host* h = run(Case());
    fakepy::g_py.encodings = false;
    fakepy::g_py.app_interface = true;
    exe_init();   // the pre-call asks the gate; the post-call reads the generation band
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);
    TK_CHECK(log_has("python-bridge ready marker=CvAppInterface"));
    TK_CHECK(log_has("module=bts-latitude gate verdict=active kind=single multiplayer=off"));
    TK_CHECK(live(h));   // the capability is visible from the pre-call on: the map script's beforeInit sees it
    TK_CHECK(log_has("module=bts-latitude latitude-rows read origin=new-map outcome=band"));
    TK_CHECK(!log_has("before-game-python"));
    TK_CHECK(!log_has("kind=unknown"));
    exe_setup();
    TK_CHECK(civ4cef::latitude::process_core().cache.has_band);
    int32_t v = 0;
    TK_CHECK(civ4cef::latitude::lookup(0, &v));
    TK_CHECK_EQ(v, 90);   // the stock percent-degrees formula at the band's bottom row: |-90|
    TK_CHECK_EQ(log_count("python-bridge ready"), 1u);
}

// The converse, the live failure of 2026-12-03 reproduced off-game: neither marker (the publication-time state, and the
// stock game's state before generation under the loader's first test). The session read is refused, the kind is unknown
// (not-ready), the gate is inert and nothing is read.
void test_a_stock_new_game_before_either_marker_is_inert_and_reads_nothing() {
    Host* h = run(Case());
    fakepy::g_py.encodings = false;
    exe_new_map();
    TK_CHECK(log_has("module=bts-latitude session-kind result=phase reason=before-game-python"));
    TK_CHECK(log_has("kind=unknown reason=not-ready"));
    check_inert(h, "unknown");
    TK_CHECK(log_has("module=bts-latitude latitude-rows inert origin=new-map pending-lookups=0"));
    TK_CHECK_EQ(fakepy::g_py.session_calls, 0u);
    TK_CHECK(!log_has("python-bridge ready"));
}

void test_a_new_game_gets_its_own_verdict() {
    Host* h = run(Case());
    exe_new_map();
    TK_CHECK(live(h));
    fakepy::g_py.session = 2;   // the next game is a network game
    exe_new_map();
    TK_CHECK(!live(h));
    int32_t v = 0;
    TK_CHECK(!civ4cef::latitude::lookup(31, &v));
    fakepy::g_py.session = 1;
    exe_new_map();
    TK_CHECK(live(h));
    TK_CHECK(civ4cef::latitude::process_core().cache.has_band);
}

// FIX-002 acceptance: the stock adapter is disabled on a C2C DLL. The host matches the DLL's CodeView identity against the
// descriptor's set at gamedll-ready; the C2C DLL's identity (the shipped r11687, age 1) is in no entry.
void test_a_c2c_dll_never_starts_the_module() {
    Case c;
    c.guid = kC2cGuid;
    Host* h = run(c);
    TK_CHECK_EQ(log_count("module=bts-latitude not-loaded reason=identity-mismatch"), 1u);
    TK_CHECK(!log_has("applied plan=mod-dll"));
    check_untouched_and_silent(h);
    TK_CHECK(host_module(h, "bts-latitude")->state == HostModState::Refused);
}

void test_another_age_or_a_changed_guid_never_starts_the_module() {
    Case age;
    age.age = kStockAge + 1;   // the PDB-style age of a C2C build; a stock DLL has age 1
    Host* h = run(age);
    TK_CHECK_EQ(log_count("module=bts-latitude not-loaded reason=identity-mismatch"), 1u);
    check_untouched_and_silent(h);

    // One bit of the stored GUID changed: another build.
    h = fresh_host(nullptr);
    reset_fakes();
    pebuild::set_delay_imports(&g_arena->exe, "CvGameCoreDLL.dll", kDelay, 5);
    pebuild::set_exports(&g_arena->mod, kExportNames, 5);
    for (uint32_t i = 0; i < 3; ++i) {
        *exe_slot(i) = thunk_addr();
    }
    prologue(&g_arena->mod.bytes[kFnRva]);
    make_window(&g_window, g_arena->mod.bytes, kFnRva);
    set_identity(kGogGuid, kStockAge);
    g_arena->mod.bytes[pebuild::kCodeViewRva + 4] ^= 0x01;   // the stored GUID differs by one bit
    g_lookup = Lookup::Fake;
    snapshot_pristine();
    HostModuleExports e = {module_describe, module_init, module_on_phase, module_shutdown};
    TK_CHECK(host_add_module(h, e, "bts-latitude.dll") == CIVML_OK);
    host_start(h);
    host_mod_loaded(h, mod_span(), true, nullptr, CIVML_LOCK_HELD_BY_SELF);
    host_library_loaded(h, mod_span(), true, nullptr, 0, false);
    TK_CHECK(log_has("module=bts-latitude not-loaded reason=identity-mismatch"));
    check_untouched_and_silent(h);
}

// A window that does not verify: the host verifies every site of the plan before it writes any, disables the module with
// one line, and the game DLL is as it was. The capability the module announced in module_init goes with the disable.
void test_a_window_that_does_not_verify_leaves_everything_alone() {
    Case c;
    c.bad_hash = true;
    Host* h = run(c);
    const CivmlModule* m = host_module(h, "bts-latitude");
    TK_CHECK(m != nullptr && m->state == HostModState::Disabled);
    TK_CHECK_EQ(log_count("module=bts-latitude disabled"), 1u);
    TK_CHECK(log_has("reason=offset-miss"));
    check_untouched_and_silent(h);
}

// The module's REAL compiled-in window against the fake image: the published signature cannot match a synthetic image, so it
// is held to the same outcome (this is what a wrong game build, with an identity in the set, does).
void test_the_real_compiled_in_window_against_a_foreign_image_disables_the_module_and_writes_nothing() {
    Case c;
    c.lookup = Lookup::Real;
    Host* h = run(c);
    const CivmlModule* m = host_module(h, "bts-latitude");
    TK_CHECK(m != nullptr && m->state == HostModState::Disabled);
    TK_CHECK_EQ(log_count("module=bts-latitude disabled"), 1u);
    TK_CHECK(!log_has("applied plan=mod-dll"));
    check_untouched_and_silent(h);
}

// The capability is announced only while the module runs: a disable at run time takes it away at once.
void test_a_disable_at_run_time_withdraws_the_capability() {
    Case c;
    Host* h = run(c);
    exe_new_map();   // single player: active, so the capability is live
    TK_CHECK(bridge_capability_live(h, civ4cef::latitude::kCapabilityId));
    CivmlModule* m = &h->modules[0];
    TK_CHECK(h->api.request_disable(m, "test") == CIVML_OK);
    host_safe_point(h);
    TK_CHECK(!bridge_capability_live(h, civ4cef::latitude::kCapabilityId));
    TK_CHECK_EQ(bridge_capability_count(h, nullptr), 0u);
    TK_CHECK(m->state == HostModState::Disabled);
}

// CEF-003 item 5, bridge absent: a loader table without the Python bridge is refused by the module before it places
// anything, and the game DLL and the exe are as built. (This adapter has no PDB map and no symbol: the two map items of the carry
// list do not apply to it; its unexpected-byte and identity items are the tests above.)
void test_a_loader_without_the_python_bridge_disables_the_module_and_writes_nothing() {
    Case c;
    c.old_table = true;
    Host* h = run(c);
    TK_CHECK(log_has("reason=python-bridge-absent"));
    TK_CHECK(host_module(h, "bts-latitude")->state == HostModState::Disabled);
    TK_CHECK_EQ(log_count("module=bts-latitude disabled"), 1u);
    check_untouched_and_silent(h);
}

// CEF-002 item 5: what the host reads back of the descriptor.
void test_the_host_reads_back_a_gamestate_derived_descriptor_with_the_session_gate_need() {
    Host* h = fresh_host(nullptr);
    reset_fakes();
    HostModuleExports e = {module_describe, module_init, module_on_phase, module_shutdown};
    TK_CHECK(host_add_module(h, e, "bts-latitude.dll") == CIVML_OK);
    const CivmlModule* m = host_module(h, "bts-latitude");
    TK_CHECK(m != nullptr);
    if (m == nullptr) {
        return;
    }
    TK_CHECK_EQ(m->effect, static_cast<uint32_t>(CIVML_EFFECT_GAMESTATE));
    TK_CHECK_EQ(m->state_kind, static_cast<uint32_t>(CIVML_STATE_DERIVED));
    TK_CHECK_EQ(m->target_kind, static_cast<uint32_t>(CIVML_TARGET_MOD_DLL));
    TK_CHECK((m->needs & CIVML_NEEDS_SESSION_GATE) != 0u);
    TK_CHECK((m->needs & CIVML_NEEDS_PDB_MAP) == 0u);   // a hashed window, no map
    TK_CHECK(m->has_scope);
    TK_CHECK(m->state == HostModState::Described);
    TK_CHECK_EQ(log_count("refused"), 0u);
}

// The capability is live only while the module runs and is active: hidden before the first game, hidden while inert, gone
// at once on a disable, and nothing brings it back.
void test_the_capability_is_live_only_while_the_module_runs_and_is_active() {
    Host* h = run(Case());
    TK_CHECK(!live(h));
    exe_new_map();
    TK_CHECK(live(h));
    fakepy::g_py.session = 2;
    exe_new_map();   // a network game without consent: inert, hidden at once, still announced
    TK_CHECK(!live(h));
    TK_CHECK_EQ(bridge_capability_count(h, host_module(h, "bts-latitude")), 1u);
    fakepy::g_py.session = 1;
    exe_new_map();
    TK_CHECK(live(h));
    CivmlModule* m = &h->modules[0];
    TK_CHECK(h->api.request_disable(m, "test") == CIVML_OK);
    host_safe_point(h);
    TK_CHECK(m->state == HostModState::Disabled);
    TK_CHECK(!live(h));
    TK_CHECK_EQ(bridge_capability_count(h, nullptr), 0u);
    int32_t v = 0;
    TK_CHECK(!civ4cef::latitude::lookup(31, &v));   // the core is back to pass-through: stock latitudes
}

void test_a_disable_while_inert_leaves_no_capability() {
    Case c;
    c.session = 2;
    Host* h = run(c);
    exe_new_map();
    TK_CHECK(!live(h));
    CivmlModule* m = &h->modules[0];
    TK_CHECK(h->api.request_disable(m, "test") == CIVML_OK);
    host_safe_point(h);
    TK_CHECK(m->state == HostModState::Disabled);
    TK_CHECK(!live(h));
    TK_CHECK_EQ(bridge_capability_count(h, nullptr), 0u);
}

// ---------------------------------------------------------------- the active mod (SDK-001 11.8, CEF-003 item 5)

// The host reads the process's command line (here the fixture's HostEnv); the adapter supports the unmodded game only (`mods=base`).
// On any mod and on an unreadable `mod=` it applies nothing and asks to be disabled with `mod-not-supported`, which the loader turns into
// its normal disable at the next safe point. The check is the first thing module_init does: no detour, no map-watch registration, no capability.
void check_mod_stood_down(Host* h, const char* adapter_detail) {
    host_safe_point(h);   // the loader settles the adapter's request
    TK_CHECK(log_has("disabling reason=mod-not-supported detail="));      // the adapter's one line
    TK_CHECK(log_has(adapter_detail));
    TK_CHECK_EQ(log_count("disabling reason="), 1u);
    TK_CHECK(log_has("module=bts-latitude disabled target=module site=request reason=requested detail=mod-not-supported"));   // the loader's disable of the request
    TK_CHECK(host_module(h, "bts-latitude")->state == HostModState::Disabled);
    TK_CHECK(!log_has("applied plan="));
    TK_CHECK(!live(h));
    TK_CHECK_EQ(bridge_capability_count(h, nullptr), 0u);
    check_untouched_and_silent(h);
}

void test_a_mod_stands_the_adapter_down() {
    Case c;
    c.mod_kind = CIVML_MOD_FOLDER;
    c.mod_folder = "Caveman2Cosmos";
    Host* h = run(c);
    check_mod_stood_down(h, "active-mod=folder name=Caveman2Cosmos");
}

void test_an_unknown_active_mod_stands_the_adapter_down() {
    Case c;
    c.mod_kind = CIVML_MOD_UNKNOWN;
    c.mod_folder = nullptr;
    Host* h = run(c);
    check_mod_stood_down(h, "active-mod=unknown");
}

void test_the_unmodded_game_runs_as_before() {
    Host* h = run(Case());
    TK_CHECK(!log_has("mod-not-supported"));
    TK_CHECK(!log_has("disabling reason="));
    TK_CHECK(log_has("applied plan="));
    TK_CHECK_EQ(bridge_capability_count(h, host_module(h, "bts-latitude")), 1u);
}

// The map watch is registered after the detour, so module_init itself must fail: the loader then never applies the detour.
void test_a_refused_map_watch_applies_nothing() {
    Case c;
    c.no_watch = true;
    Host* h = run(c);
    TK_CHECK_EQ(log_count("disabling reason=map-watch-refused"), 1u);
    TK_CHECK(host_module(h, "bts-latitude")->state == HostModState::Disabled);
    TK_CHECK(!log_has("reverted undone=1"));
    check_untouched_and_silent(h);
}

}  // namespace

int main() {
    TK_RUN(test_the_unmodded_game_runs_as_before);
    TK_RUN(test_a_mod_stands_the_adapter_down);
    TK_RUN(test_an_unknown_active_mod_stands_the_adapter_down);
    TK_RUN(test_a_gog_identity_runs_applies_the_detour_and_announces);
    TK_RUN(test_a_steam_identity_runs_applies_the_detour_and_announces);
    TK_RUN(test_it_loads_without_multiplayer_on_and_its_capability_waits_for_the_gate);
    TK_RUN(test_single_player_is_active_at_a_new_map_and_a_load);
    TK_RUN(test_a_cold_load_reads_through_the_real_gate_and_bridge);
    TK_RUN(test_the_gate_is_asked_in_the_init_pre_call_and_its_verdict_reused);
    TK_RUN(test_hotseat_counts_as_single_player);
    TK_RUN(test_a_network_game_without_consent_is_inert_at_a_new_map_and_a_load);
    TK_RUN(test_a_cold_network_load_is_inert_and_logs_the_inert_line);
    TK_RUN(test_a_play_by_email_game_counts_as_network);
    TK_RUN(test_a_network_game_with_consent_is_active_with_a_warning);
    TK_RUN(test_a_game_that_cannot_answer_is_unknown_and_follows_consent);
    TK_RUN(test_a_stock_new_game_reads_when_only_the_entry_module_is_imported);
    TK_RUN(test_a_stock_new_game_before_either_marker_is_inert_and_reads_nothing);
    TK_RUN(test_a_new_game_gets_its_own_verdict);
    TK_RUN(test_a_c2c_dll_never_starts_the_module);
    TK_RUN(test_another_age_or_a_changed_guid_never_starts_the_module);
    TK_RUN(test_a_window_that_does_not_verify_leaves_everything_alone);
    TK_RUN(test_the_real_compiled_in_window_against_a_foreign_image_disables_the_module_and_writes_nothing);
    TK_RUN(test_a_refused_map_watch_applies_nothing);
    TK_RUN(test_a_disable_at_run_time_withdraws_the_capability);
    TK_RUN(test_a_loader_without_the_python_bridge_disables_the_module_and_writes_nothing);
    TK_RUN(test_the_host_reads_back_a_gamestate_derived_descriptor_with_the_session_gate_need);
    TK_RUN(test_the_capability_is_live_only_while_the_module_runs_and_is_active);
    TK_RUN(test_a_disable_while_inert_leaves_no_capability);
    return tk_finish();
}

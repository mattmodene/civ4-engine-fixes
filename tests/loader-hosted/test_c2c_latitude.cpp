// tests/loader-hosted/test_c2c_latitude.cpp
//
// Purpose: the C2C latitude adapter (adapters/c2c/latitude/) run THROUGH THE LOADER'S OWN MODULE HOST
//          (civ4-mod-loader core/modhost.cpp), with a FAKE mod DLL: the loader's synthetic exe and mod image
//          (tests/native/host_fixture.h), a synthetic PDB symbol map of it (the symbol and the member, at synthetic places) and a
//          hashed window computed over the fake function's own bytes. The adapter's real exports are handed to the host as the
//          shell hands it a loaded DLL. What is proved (FIX-002 items 2 and 3, CEF-003 items 2 and 5): the adapter is an adapter of
//          whatever mod DLL loads (no identity set: a DLL of any identity starts it) and needs a PDB map; on a verified plan its one
//          PDB-symbol detour is applied at the symbol, the library registers with the loader's map watch, the exe's three CvMap
//          calls reach it through the loader's own slot wrappers (map_slots.h), and `latitude-rows/1` is announced only for a module
//          that runs. A missing map (none, another build's, another age), a missing symbol or member, a window that does not verify
//          and a member of another type stand the module down with one reason and `notice=fix-not-applied`, nothing written and
//          nothing announced; so does another mod. The adapter's read build is the fixture's own (c2c_test_builds.inc, named by
//          -DC2C_LATITUDE_BUILDS_TABLE); no shipped build, byte or address is here. The session gate runs through the loader's REAL
//          `session_gate` (its policy, its bridge and its log lines) over a small fake Python (fake_python.h): single player and
//          hotseat active, a network or play-by-email game inert (no row read, no capability, stock latitudes) unless
//          `multiplayer=on`, the game unable to answer inert too. The loader's map watch not ON: a held slot withholds the
//          capability; a watch withdrawn after the announcement (`slot-foreign`, `mod-dll-unloaded`) turns every lookup to
//          pass-through. Built only by `make test-loader-hosted` (mk/loader-hosted.mk), as its own binary: the two modules' exports
//          have one set of names.
// Authors: Matt Modene (@mattmodene)

#include <string.h>
#include <sys/mman.h>

#include "fake_python.h"
#include "host_fixture.h"
#include "map_pool.h"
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

constexpr uint32_t kSymRva = 0x1100;   // the fake function, in the fixture's fake mod image
constexpr uint32_t kHint = 0x1060;     // the committed window's own RVA, "in the build it was taken from": the module must not pass it on
constexpr uint32_t kRowOffset = 40;    // a synthetic member offset
constexpr const char* kSymbol = "?getLatitudeMinutes@CvPlot@@QBEHXZ";
constexpr const char* kRowMember = "CvPlot::m_iY";
constexpr const char* kWindowLabel = "c2c-r11687-6af40fb9";
// The exe's delay imports: the three CvMap exports, each at an even slot (the host takes the slot's address as a
// pointer-sized word, and this test is a 64-bit host program, so a slot must be 8-aligned: odd slots hold two fillers).
// The fake mod DLL exports all five names, sorted, as the host's recognition rule wants every delay import found there.
const char* const kImports[5] = {"?init@CvMap@@QAEXPAUCvMapInitData@@@Z", "Filler1", "?reset@CvMap@@QAEXPAUCvMapInitData@@@Z",
                                 "Filler2", "?setupGraphical@CvMap@@QAEXXZ"};
const char* const kExports[5] = {"?init@CvMap@@QAEXPAUCvMapInitData@@@Z", "?reset@CvMap@@QAEXPAUCvMapInitData@@@Z",
                                 "?setupGraphical@CvMap@@QAEXXZ", "Filler1", "Filler2"};

void fake_images() {
    pebuild::set_delay_imports(&g_arena->exe, "CvGameCoreDLL.dll", kImports, 5);
    pebuild::set_exports(&g_arena->mod, kExports, 5);
    map_slots::map_unresolved();   // the exe's binding thunk in each slot, until the export is resolved
    prologue(&g_arena->mod.bytes[0x1040]);
}

WindowStore g_window;
bool g_have_window = true;

}  // namespace

// The adapter's signature lookup seam: the fixture's own window, under the label the module asks for.
extern "C" const CivmlWindow* civml_sig_find(const char* build_label, const char* name) {
    if (g_have_window && build_label != nullptr && name != nullptr && strcmp(build_label, kWindowLabel) == 0 &&
        strcmp(name, "latitude-minutes") == 0) {
        return &g_window.w;
    }
    return nullptr;
}

namespace {

// The images as the test built them, before the host ran (the three `ret` stubs the test writes after the start are
// applied to the copy too): a module that does not run leaves both byte-identical (CEF-003 item 5, no partial application).
uint8_t g_pristine_mod[sizeof(pebuild::Image::bytes)];
uint8_t g_pristine_exe[sizeof(pebuild::Image::bytes)];

void snapshot_pristine() {
    memcpy(g_pristine_mod, g_arena->mod.bytes, sizeof g_pristine_mod);
    memcpy(g_pristine_exe, g_arena->exe.bytes, sizeof g_pristine_exe);
}

void check_images_unmodified() {
    TK_CHECK(memcmp(g_pristine_mod, g_arena->mod.bytes, sizeof g_pristine_mod) == 0);
    TK_CHECK(memcmp(g_pristine_exe, g_arena->exe.bytes, sizeof g_pristine_exe) == 0);
}

// What a disabled module leaves: both images as built, nothing announced, and the host's state Disabled (or Refused).
void check_runs_unmodified_and_silent(Host* h, const char* reason_word) {
    check_images_unmodified();
    TK_CHECK(!bridge_capability_live(h, civ4cef::latitude::kCapabilityId));
    TK_CHECK_EQ(bridge_capability_count(h, nullptr), 0u);
    TK_CHECK(!log_has("applied plan=mod-dll"));
    if (reason_word != nullptr) {
        TK_CHECK(log_has(reason_word));
    }
}

struct Case {
    bool     multiplayer_on = false;  // the base section's `multiplayer=on`: consent for a network game (no longer needed to load)
    long     session = 1;             // what the fake game answers to session_kind(): 1 single, 2 network, 3 hotseat, 4 PBEM
    bool     python = true;           // the bridge is published (the exe's DLLPublishToPython returned)
    bool     bad_hash = false;        // the window's hash is wrong: it does not verify at the symbol
    bool     add_map = true;          // false: no PDB map is offered at all
    bool     other_guid_map = false;  // the offered map is of another build
    uint32_t map_age = pebuild::kAge; // the offered map's PDB age
    bool     no_symbol = false;       // the map lacks the function
    bool     no_field = false;        // the map lacks the row member
    PdbTypeKind field_kind = PdbTypeKind::Sint;   // the row member's type in the map
    uint32_t field_size = 2;
    bool     mod_dll_loads = true;    // false: no mod DLL ever loads (the exe never maps one)
    bool     flip_guid = false;       // the fake mod DLL's GUID differs by one bit from the read build (log context only)
    bool     old_table = false;       // a loader table with no Python bridge at all
    uint32_t mod_kind = CIVML_MOD_FOLDER;          // the active mod the host reads from the command line (SDK-001 11.8 `mod_folder`)
    const char* mod_folder = "Caveman2Cosmos";     // its folder name; the adapter supports this one only
    bool     holder = false;  // another module interposes the exe's CvMap::init slot itself: the loader's watch cannot arm (slot-held)
    bool     no_watch = false;  // the loader refuses the map handler
};

Host* g_run_host = nullptr;   // the host the exe's map calls settle the slots against (map_slots.h)

// The synthetic symbol map of the fake mod DLL, offered to the host as the manager's generated file is read at start.
void offer_map(Host* h, const Case& c) {
    uint8_t guid[16];
    memcpy(guid, pebuild::kGuid, sizeof guid);
    if (c.flip_guid) {
        guid[0] ^= 0x01;
    }
    if (c.other_guid_map) {
        guid[1] ^= 0x01;
    }
    static PdbMap map;
    TK_CHECK(map_pool::init(&map, guid, c.map_age));
    // Every map holds one unrelated entry of each kind, so that a map lacking the adapter's entry is not an empty one.
    TK_CHECK(pdbmap_add(&map, "?other@@3HA", 11, 0x1180) == PdbMapStatus::Ok);
    if (!c.no_symbol) {
        TK_CHECK(pdbmap_add(&map, kSymbol, strlen(kSymbol), kSymRva) == PdbMapStatus::Ok);
    }
    if (!c.no_field) {
        TK_CHECK(pdbmap_add_field(&map, kRowMember, strlen(kRowMember), kRowOffset, pdb_type_scalar(c.field_kind, c.field_size)) ==
                 PdbMapStatus::Ok);
    }
    static char text[4096];
    char leaf[kPdbMapFileMax];
    const size_t n = pdbmap_format(&map, text, sizeof text);
    TK_CHECK(n > 0 && pdbmap_file_name(map.guid, map.age, leaf, sizeof leaf));
    TK_CHECK(host_add_pdb_map(h, leaf, text, n) == PdbMapStatus::Ok);
}

// One start: the adapter added, the map offered, host_start, and the mod DLL mapped (context B).
// The loader refuses the map handler.
CivmlStatus CIVML_CDECL refuse_map_watch(CivmlModule*, CivmlMapEventFn, uint32_t) {
    return CIVML_ERR_CONFLICT;
}

Host* run(const Case& c) {
    g_env_mod_kind = c.mod_kind;
    g_env_mod_folder = c.mod_folder;
    Host* h = fresh_host(c.multiplayer_on ? parse_config("[c2c-latitude]\nmultiplayer=on\n") : nullptr);
    g_run_host = h;
    reset_fakes();
    fakepy::reset();
    if (c.old_table) {
        // a loader without the bridge: its functions are absent (the table keeps `mod_folder`, which the adapter needs first)
        memset(reinterpret_cast<uint8_t*>(&h->api) + offsetof(CivmlHostApi, capability_set), 0,
               offsetof(CivmlHostApi, mod_folder) - offsetof(CivmlHostApi, capability_set));
    }
    fakepy::g_py.session = c.session;
    h->env.python_lookup = fakepy::lookup;
    if (c.no_watch) {
        h->api.map_watch = refuse_map_watch;
    }
    // The exe delay-imports the three CvMap exports and the fake mod DLL exports them (the host's recognition rule).
    fake_images();
    prologue(&g_arena->mod.bytes[kSymRva]);
    for (uint32_t i = 16; i < kWindowLen; ++i) {
        g_arena->mod.bytes[kSymRva + i] = 0x90;
    }
    if (c.flip_guid) {
        g_arena->mod.bytes[pebuild::kCodeViewRva + 4] ^= 0x01;   // the stored GUID differs by one bit
    }
    // The window as the shipped table hands it out (tools/gen-sigtable.py from a .sighash): its rva is the IMAGE RVA it was read
    // at in the build it was taken from, which the module sets to 0 for the PDB site (the loader refuses any other value).
    make_window(&g_window, g_arena->mod.bytes, kSymRva, c.bad_hash);
    g_window.w.rva = kHint;
    g_have_window = true;
    snapshot_pristine();
    if (c.holder) {
        FakeSpec& holder = fake(0, "holder");   // a fixture module (host_fixture.h) that claims the init slot first (HOOK-001 item 2)
        holder.interpose_name = kImports[0];
        TK_CHECK(add(h, 0) == CIVML_OK);
    }
    HostModuleExports e = {module_describe, module_init, module_on_phase, module_shutdown};
    TK_CHECK(host_add_module(h, e, "c2c-latitude.dll") == CIVML_OK);
    if (c.add_map) {
        offer_map(h, c);
    }
    host_start(h);
    if (!c.mod_dll_loads) {
        host_exit(h);   // no mod DLL ever loaded: the adapter was held and is never started
        return h;
    }
    host_mod_loaded(h, mod_span(), true, nullptr, CIVML_LOCK_HELD_BY_SELF);
    host_library_loaded(h, mod_span(), true, nullptr, 0, false);   // gamedll-ready: the held adapter starts, no identity compared
    // The originals the loader hands back are the fake mod DLL's export entries: make the three of them a bare `ret`, so
    // the replacements can be called as the exe calls them.
    TK_CHECK_EQ(mprotect(g_arena, sizeof(Arena), PROT_READ | PROT_WRITE | PROT_EXEC), 0);
    for (uint32_t i = 0; i < 3; ++i) {
        g_arena->mod.bytes[0x1000 + 0x10 * i] = 0xC3;
        g_pristine_mod[0x1000 + 0x10 * i] = 0xC3;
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

void test_a_verified_plan_runs_and_announces_the_capability() {
    Host* h = run(Case());
    TK_CHECK(log_has("module=c2c-latitude applied plan=mod-dll"));
    TK_CHECK(!log_has("by=scan"));
    TK_CHECK(!log_has("disabling reason="));            // the adapter stood nothing down
    TK_CHECK(!log_has("notice=fix-not-applied"));
    TK_CHECK(log_has("attempting PDB-located site, coverage=read"));   // the fixture's DLL is the read build (log context)
    TK_CHECK_EQ(g_arena->mod.bytes[kSymRva], 0xE9u);   // the entry jump, at the symbol's address
    TK_CHECK_EQ(g_arena->mod.bytes[kHint], g_pristine_mod[kHint]);   // and nothing at the window's own RVA
    TK_CHECK_EQ(g_arena->mod.bytes[0x1000], 0xC3u);    // the export entries around it are untouched (the test's `ret` stub)
    TK_CHECK(!live(h));   // announced, and hidden by the loader until the module's first gate call of a game
    TK_CHECK_EQ(bridge_capability_count(h, host_module(h, "c2c-latitude")), 1u);
    exe_new_map();        // a single-player game: the gate says active
    TK_CHECK(live(h));
}

// FIX-002 item 3: a mod DLL of any identity starts the adapter (the host compares no GUID, age or folder) when there is a map
// of it; the identity is log context, and one with no coverage read is `coverage=unread`.
void test_a_dll_of_any_identity_starts_the_adapter_and_logs_unread() {
    Case c;
    c.flip_guid = true;
    Host* h = run(c);
    TK_CHECK(!log_has("identity-mismatch"));
    TK_CHECK(!log_has("held reason=mod-scope"));
    TK_CHECK(host_module(h, "c2c-latitude")->state == HostModState::Running);
    TK_CHECK(log_has("attempting PDB-located site, coverage=unread"));
    TK_CHECK_EQ(g_arena->mod.bytes[kSymRva], 0xE9u);
    exe_new_map();
    TK_CHECK(live(h));
}

void test_it_loads_without_multiplayer_on_and_its_capability_waits_for_the_gate() {
    // CEF-002 items 3 and 5: the module declares the session gate, so the loader no longer needs
    // `multiplayer=on` to load it. Until its first gate call of a game it is inert, and the capability is hidden.
    Host* h = run(Case());
    TK_CHECK(log_has("module=c2c-latitude applied plan=mod-dll"));
    TK_CHECK(!log_has("needs-multiplayer-on"));
    TK_CHECK(!log_has("without session-gate"));   // it carries the bit: no warning at load
    TK_CHECK_EQ(g_arena->mod.bytes[kSymRva], 0xE9u);
    TK_CHECK(!live(h));
    TK_CHECK_EQ(fakepy::g_py.session_calls, 0u);
}

// ---- the session gate through the loader's real session_gate -----------------------------------------------------------

void test_single_player_is_active_at_a_new_map_and_a_load() {
    Host* h = run(Case());
    exe_new_map();
    TK_CHECK(log_has("session: kind=single"));
    TK_CHECK(log_has("module=c2c-latitude gate verdict=active kind=single multiplayer=off"));
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);   // once for the new map: the check read and the post-call do not ask again
    TK_CHECK(live(h));
    TK_CHECK(civ4cef::latitude::process_core().cache.has_band);
    int32_t v = 0;
    TK_CHECK(civ4cef::latitude::lookup(0, &v));
    TK_CHECK_EQ(v, -5400);   // the band's bottom row on the C2C signed-minutes formula, -90 degrees
    TK_CHECK(fakepy::g_py.info_calls >= 1u && fakepy::g_py.script_calls >= 2u);
    exe_teardown();   // quit to the menu: nothing asked, nothing read, stock latitudes until the next game
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);
    TK_CHECK(!civ4cef::latitude::lookup(0, &v));
    exe_load();       // a warm load
    TK_CHECK_EQ(fakepy::g_py.session_calls, 2u);   // a load asks at setupGraphical
    TK_CHECK(log_has("module=c2c-latitude latitude-rows read origin=load outcome=band"));
    TK_CHECK(live(h));
    TK_CHECK(civ4cef::latitude::lookup(0, &v));
    TK_CHECK(!log_has("kind=unknown"));
    TK_CHECK(!log_has("multiplayer=on every player"));   // no consent warning: a single-player game
}

// A cold load: launched straight into Load Game, the exe's first map call is the load's setupGraphical (latitude session sitting 1,
// L3). It is read through the loader's real session gate and Python bridge.
void test_a_cold_load_reads_through_the_real_gate_and_bridge() {
    Host* h = run(Case());
    TK_CHECK_EQ(fakepy::g_py.session_calls, 0u);
    exe_load();
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);
    TK_CHECK(log_has("module=c2c-latitude gate verdict=active kind=single multiplayer=off"));
    TK_CHECK(log_has("module=c2c-latitude latitude-rows read origin=load outcome=band"));
    TK_CHECK(log_has("pending-lookups=0"));
    TK_CHECK(fakepy::g_py.info_calls >= 1u && fakepy::g_py.script_calls >= 2u);
    TK_CHECK(live(h));
    TK_CHECK(civ4cef::latitude::process_core().cache.has_band);
    int32_t v = 0;
    TK_CHECK(civ4cef::latitude::lookup(0, &v));
    TK_CHECK_EQ(v, -5400);
}

void test_the_gate_is_asked_in_the_init_pre_call_and_its_verdict_reused() {
    // FIX-002 item 4 and the owner's timing rule: the verdict is read before CvMap::init runs, so every map-script hook of
    // the game sees it; the init post-call and setupGraphical-post reuse it. The original init here is a bare `ret`, so
    // what is observable is that one call of the replacement asked once, and that the later steps ask nothing.
    Host* h = run(Case());
    TK_CHECK_EQ(fakepy::g_py.session_calls, 0u);
    exe_init();
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);
    TK_CHECK(log_has("c2c-latitude gate verdict=active kind=single"));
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
    TK_CHECK(log_has("module=c2c-latitude gate verdict=active kind=hotseat multiplayer=off"));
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
    TK_CHECK(log_has("module=c2c-latitude latitude-rows inert origin=new-map pending-lookups=0"));
    exe_teardown();   // a warm load of a network game: the same
    exe_load();
    check_inert(h, "network");
    TK_CHECK_EQ(fakepy::g_py.session_calls, 2u);
    TK_CHECK(log_has("module=c2c-latitude latitude-rows inert origin=load"));
}

// A cold network load without consent: asked, inert, nothing read, and the core's inert line is in the log (MP-3).
void test_a_cold_network_load_is_inert_and_logs_the_inert_line() {
    Case c;
    c.session = 2;
    Host* h = run(c);
    exe_load();
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);
    check_inert(h, "network");
    TK_CHECK(log_has("module=c2c-latitude latitude-rows inert origin=load pending-lookups=0"));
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
    TK_CHECK(log_has("module=c2c-latitude gate verdict=active kind=network multiplayer=on"));
    TK_CHECK(log_has("multiplayer=on every player must run the same module and configuration"));
    TK_CHECK(live(h));
    TK_CHECK(civ4cef::latitude::process_core().cache.has_band);
}

void test_a_game_that_cannot_answer_is_unknown_and_follows_consent() {
    // Not published (the bridge is not ready): the game cannot answer; the safe reading is inert without consent.
    Case c;
    c.python = false;
    Host* h = run(c);
    exe_new_map();
    TK_CHECK(log_has("kind=unknown reason=not-ready"));
    check_inert(h, "unknown");
    // A bad answer (outside 1..4): the same.
    Case b;
    b.session = 9;
    Host* h2 = run(b);
    exe_new_map();
    TK_CHECK(log_has("kind=unknown reason=bad-result"));
    check_inert(h2, "unknown");
    // With consent, unknown is active (with the warning).
    Case k;
    k.session = 9;
    k.multiplayer_on = true;
    Host* h3 = run(k);
    exe_new_map();
    TK_CHECK(log_has("module=c2c-latitude gate verdict=active kind=unknown multiplayer=on"));
    TK_CHECK(live(h3));
}

// The loader's readiness test, as the C2C adapter sees it (SDK-003 item 11 in civ4-mod-loader).
// Caveman2Cosmos's own start-up imports the codec package before the entry-point module, so in game the latch is set by
// `encodings` (the other tests); these two pin that the adapter reads the same with the entry-point module alone, and stays
// inert with neither marker.
void test_a_new_game_reads_when_only_the_entry_module_is_imported() {
    Host* h = run(Case());
    fakepy::g_py.encodings = false;
    fakepy::g_py.app_interface = true;
    exe_init();
    TK_CHECK_EQ(fakepy::g_py.session_calls, 1u);
    TK_CHECK(log_has("python-bridge ready marker=CvAppInterface"));
    TK_CHECK(log_has("module=c2c-latitude gate verdict=active kind=single multiplayer=off"));
    TK_CHECK(live(h));
    TK_CHECK(log_has("module=c2c-latitude latitude-rows read origin=new-map outcome=band"));
    TK_CHECK(!log_has("before-game-python"));
    exe_setup();
    TK_CHECK(civ4cef::latitude::process_core().cache.has_band);
    TK_CHECK_EQ(log_count("python-bridge ready"), 1u);
}

void test_a_new_game_before_either_marker_is_inert_and_reads_nothing() {
    Host* h = run(Case());
    fakepy::g_py.encodings = false;
    exe_new_map();
    TK_CHECK(log_has("module=c2c-latitude session-kind result=phase reason=before-game-python"));
    TK_CHECK(log_has("kind=unknown reason=not-ready"));
    check_inert(h, "unknown");
    TK_CHECK(log_has("module=c2c-latitude latitude-rows inert origin=new-map pending-lookups=0"));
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
    TK_CHECK(!civ4cef::latitude::process_core().cache.has_band);
    int32_t v = 0;
    TK_CHECK(!civ4cef::latitude::lookup(31, &v));
    fakepy::g_py.session = 1;
    exe_new_map();
    TK_CHECK(live(h));
    TK_CHECK(civ4cef::latitude::process_core().cache.has_band);
}

// What a stand-down of the verified plan leaves: both images as built, nothing announced, the module Disabled at the next safe
// point, one line of the adapter's own naming the reason and what was asked for, carrying `notice=fix-not-applied`.
void check_plan_stood_down(Host* h, const char* reason, const char* what) {
    host_safe_point(h);   // the loader settles the adapter's request
    char want[200];
    snprintf(want, sizeof want, "disabling reason=%s detail=%s notice=fix-not-applied", reason, what);
    TK_CHECK(log_has(want));
    TK_CHECK_EQ(log_count("disabling reason="), 1u);
    TK_CHECK_EQ(log_count("notice=fix-not-applied"), 1u);   // the one user-facing line
    snprintf(want, sizeof want, "module=c2c-latitude disabled target=module site=request reason=requested detail=%s", reason);
    TK_CHECK(log_has(want));
    TK_CHECK(host_module(h, "c2c-latitude")->state == HostModState::Disabled);
    TK_CHECK_EQ(g_arena->mod.bytes[kSymRva], 0x55u);
    check_runs_unmodified_and_silent(h, nullptr);
    TK_CHECK_EQ(fakepy::g_py.session_calls, 0u);   // the game was never asked: the module does not run
}

void test_a_missing_map_stands_the_adapter_down() {
    Case none;
    none.add_map = false;
    check_plan_stood_down(run(none), "no-pdb-map", kRowMember);
    Case other;
    other.other_guid_map = true;
    check_plan_stood_down(run(other), "no-pdb-map", kRowMember);
    Case age;
    age.map_age = pebuild::kAge + 1;
    check_plan_stood_down(run(age), "no-pdb-map", kRowMember);
}

void test_a_missing_entry_stands_the_adapter_down() {
    Case field;
    field.no_field = true;
    check_plan_stood_down(run(field), "symbol-not-found", kRowMember);
    Case symbol;
    symbol.no_symbol = true;
    check_plan_stood_down(run(symbol), "symbol-not-found", kSymbol);
}

void test_a_window_that_does_not_verify_stands_the_adapter_down() {
    Case c;
    c.bad_hash = true;
    check_plan_stood_down(run(c), "offset-miss", kSymbol);
}

void test_a_mismatched_field_stands_the_adapter_down() {
    Case wide;
    wide.field_size = 4;
    check_plan_stood_down(run(wide), "type-mismatch", kRowMember);
    Case unsigned_;
    unsigned_.field_kind = PdbTypeKind::Uint;
    check_plan_stood_down(run(unsigned_), "type-mismatch", kRowMember);
}

void test_no_mod_dll_at_all_is_said_at_exit_with_the_notice() {
    Case c;
    c.mod_dll_loads = false;
    Host* h = run(c);
    TK_CHECK(log_has("module=c2c-latitude not-loaded reason=no-mod-dll notice=fix-not-applied"));
    TK_CHECK(!log_has("disabling reason="));
    TK_CHECK(!bridge_capability_live(h, civ4cef::latitude::kCapabilityId));
    TK_CHECK_EQ(bridge_capability_count(h, nullptr), 0u);
    check_images_unmodified();
}

void test_a_loader_without_the_python_bridge_disables_the_module_and_writes_nothing() {
    Case c;
    c.old_table = true;   // a table with no bridge: the module's bridge check fails before it places anything
    Host* h = run(c);
    TK_CHECK(log_has("reason=python-bridge-absent"));
    TK_CHECK(host_module(h, "c2c-latitude")->state == HostModState::Disabled);
    check_runs_unmodified_and_silent(h, nullptr);
}

void test_a_never_published_bridge_means_the_game_cannot_answer_and_the_module_stays_inert() {
    // The bridge's table is there but the exe never published Python: the module runs (it placed its detour) and is inert at
    // every game start, because the gate is unknown and there is no consent. No row is read; the mod answers its stock latitudes.
    Case c;
    c.python = false;
    Host* h = run(c);
    TK_CHECK(host_module(h, "c2c-latitude")->state == HostModState::Running);
    exe_new_map();
    TK_CHECK(!live(h));
    TK_CHECK_EQ(fakepy::g_py.info_calls, 0u);
    TK_CHECK_EQ(fakepy::g_py.script_calls, 0u);
    TK_CHECK(!civ4cef::latitude::process_core().cache.has_band);
}

// ---- CEF-002: what the host reads back of the descriptor, and the capability's life -----------------------------------

void test_the_host_reads_back_a_gamestate_derived_descriptor_with_the_session_gate_need() {
    Host* h = fresh_host(nullptr);
    reset_fakes();
    HostModuleExports e = {module_describe, module_init, module_on_phase, module_shutdown};
    TK_CHECK(host_add_module(h, e, "c2c-latitude.dll") == CIVML_OK);
    const CivmlModule* m = host_module(h, "c2c-latitude");
    TK_CHECK(m != nullptr);
    if (m == nullptr) {
        return;
    }
    TK_CHECK_EQ(m->effect, static_cast<uint32_t>(CIVML_EFFECT_GAMESTATE));
    TK_CHECK_EQ(m->state_kind, static_cast<uint32_t>(CIVML_STATE_DERIVED));
    TK_CHECK_EQ(m->target_kind, static_cast<uint32_t>(CIVML_TARGET_MOD_DLL));
    TK_CHECK((m->needs & CIVML_NEEDS_SESSION_GATE) != 0u);
    TK_CHECK((m->needs & CIVML_NEEDS_MOD_ADAPTER) != 0u);   // an adapter of whatever mod DLL loads
    TK_CHECK((m->needs & CIVML_NEEDS_PDB_MAP) != 0u);       // its site and member come from the user's map
    TK_CHECK(!m->has_scope);                                // no identity set
    TK_CHECK(m->state == HostModState::Described);
    TK_CHECK_EQ(log_count("refused"), 0u);
}

void test_the_capability_is_live_only_while_the_module_runs_and_is_active() {
    Host* h = run(Case());
    TK_CHECK(!live(h));                  // running, announced, no game started yet: hidden
    exe_new_map();
    TK_CHECK(live(h));                   // running and active
    fakepy::g_py.session = 2;
    exe_new_map();                       // the next game is a network game without consent: inert, hidden at once
    TK_CHECK(!live(h));
    TK_CHECK_EQ(bridge_capability_count(h, host_module(h, "c2c-latitude")), 1u);   // still announced, so it can come back
    fakepy::g_py.session = 1;
    exe_new_map();
    TK_CHECK(live(h));
    CivmlModule* m = &h->modules[0];
    TK_CHECK(h->api.request_disable(m, "test") == CIVML_OK);
    host_safe_point(h);                  // a disable at run time: the capability is gone at once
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

// The host reads the process's command line (here the fixture's HostEnv); the adapter supports Caveman2Cosmos only. On any other mod, on
// the unmodded game and on an unreadable `mod=`, it applies nothing and asks to be disabled with `mod-not-supported`, which the loader
// turns into its normal disable at the next safe point. The check is the first thing module_init does, so no detour, no map-watch registration and
// no capability exist, no site is looked up and nothing is written.
void check_mod_stood_down(Host* h, const char* adapter_detail) {
    host_safe_point(h);   // the loader settles the adapter's request
    TK_CHECK(log_has("disabling reason=mod-not-supported detail="));      // the adapter's one line
    TK_CHECK(log_has(adapter_detail));
    TK_CHECK_EQ(log_count("disabling reason="), 1u);
    TK_CHECK(log_has("module=c2c-latitude disabled target=module site=request reason=requested detail=mod-not-supported"));   // the loader's disable of the request
    TK_CHECK(!log_has("capability-refused"));              // and the adapter announced nothing at gamedll-ready after it stood down
    TK_CHECK(host_module(h, "c2c-latitude")->state == HostModState::Disabled);
    TK_CHECK(!log_has("notice=fix-not-applied"));         // not a fix that failed to apply: this is another mod
    TK_CHECK(!log_has("located target=mod-dll"));         // no site was ever looked up
    TK_CHECK(!log_has("attempting PDB-located site"));   // and the adapter got no further than the mod check
    TK_CHECK_EQ(g_arena->mod.bytes[kSymRva], 0x55u);
    check_runs_unmodified_and_silent(h, nullptr);
    TK_CHECK_EQ(fakepy::g_py.session_calls, 0u);
}

void test_another_mod_stands_the_adapter_down() {
    Case c;
    c.mod_folder = "Other";
    Host* h = run(c);
    check_mod_stood_down(h, "active-mod=folder name=Other");
}

void test_the_unmodded_game_stands_the_adapter_down() {
    Case c;
    c.mod_kind = CIVML_MOD_BASE;
    c.mod_folder = nullptr;
    Host* h = run(c);
    check_mod_stood_down(h, "active-mod=base");
}

void test_an_unknown_active_mod_stands_the_adapter_down() {
    Case c;
    c.mod_kind = CIVML_MOD_UNKNOWN;
    c.mod_folder = nullptr;
    Host* h = run(c);
    check_mod_stood_down(h, "active-mod=unknown");
}

void test_the_matching_mod_runs_as_before() {
    Case c;   // the default case is the adapter's own mod, folder compared without regard to case
    c.mod_folder = "caveman2cosmos";
    Host* h = run(c);
    TK_CHECK(log_has("module=c2c-latitude applied plan=mod-dll"));
    TK_CHECK(!log_has("mod-not-supported"));
    TK_CHECK(!log_has("disabling reason="));
    TK_CHECK_EQ(g_arena->mod.bytes[kSymRva], 0xE9u);
    TK_CHECK_EQ(bridge_capability_count(h, host_module(h, "c2c-latitude")), 1u);
}

// ---- the loader's map watch not ON (FIX-002 item 4; owner decision 2026-12-15) -------------------------------------------

// A slot another module holds: the loader cannot arm its watch at gamedll-ready (`slot-held`), so the adapter announces
// nothing, says so in one WARN line and passes every row through; it stays running (inert, not disabled).
void test_a_held_slot_withholds_the_capability_and_passes_through() {
    Case c;
    c.holder = true;
    Host* h = run(c);
    TK_CHECK(log_has("phase=map-watch unavailable reason=slot-held"));
    TK_CHECK(log_has("module=c2c-latitude latitude-rows map-watch=unavailable capability=withheld treated=pass-through"));
    TK_CHECK_EQ(bridge_capability_count(h, host_module(h, "c2c-latitude")), 0u);   // `latitude-rows/1` is not had
    TK_CHECK(!live(h));
    TK_CHECK(host_module(h, "c2c-latitude")->state == HostModState::Running);
    TK_CHECK(!civ4cef::latitude::process_core().armed);
    int32_t v = 777;
    for (int32_t row = 0; row < 136; ++row) {
        TK_CHECK(!civ4cef::latitude::lookup(row, &v));
    }
    TK_CHECK_EQ(v, 777);
    TK_CHECK_EQ(fakepy::g_py.session_calls, 0u);
    TK_CHECK_EQ(fakepy::g_py.info_calls, 0u);
}

// The watch withdrawn after the capability was announced and a band applied: a foreign value in a slot that had not settled
// yet (`slot-foreign`, core/modhost.cpp settle_map). Here a cold load is the only map call before it, so only setupGraphical's
// slot has settled. The next lookup asks map_state, finds the watch UNAVAILABLE, marks the core dead with one WARN line, and
// every row passes through from then on: the band and the active verdict of the game before can no longer carry into a later
// game the loader would not tell the core about (CEF-002 item 3).
void test_a_watch_withdrawn_after_announce_turns_lookups_to_pass_through() {
    Host* h = run(Case());
    *map_slots::exe_slot(map_slots::kSetup) = mod_export(map_slots::kExportOf[map_slots::kSetup]);   // resolved by the exe
    host_safe_point(h);
    map_slots::call_setup();   // a cold load: gated, read
    TK_CHECK(log_has("module=c2c-latitude latitude-rows read origin=load outcome=band"));
    int32_t v = 0;
    TK_CHECK(civ4cef::latitude::lookup(0, &v));
    TK_CHECK_EQ(v, -5400);
    *map_slots::exe_slot(map_slots::kInit) = reinterpret_cast<uintptr_t>(&g_arena->exe.bytes[0x1100]);   // someone else's value
    host_safe_point(h);
    TK_CHECK(log_has("phase=map-watch unavailable reason=slot-foreign"));
    TK_CHECK(host_module(h, "c2c-latitude")->state == HostModState::Running);
    v = 777;
    for (int32_t row = 0; row < 136; ++row) {
        TK_CHECK(!civ4cef::latitude::lookup(row, &v));
    }
    TK_CHECK_EQ(v, 777);
    TK_CHECK(log_has("module=c2c-latitude latitude-rows map-watch=unavailable after=announce treated=pass-through"));
    TK_CHECK_EQ(log_count("after=announce"), 1u);   // one line for the transition, not one per lookup
    TK_CHECK(!civ4cef::latitude::process_core().armed);
}

// The same after the mod DLL is unmapped (`mod-dll-unloaded`, core/modhost.cpp drop_map_watch).
void test_a_watch_dropped_with_the_mod_dll_turns_lookups_to_pass_through() {
    Host* h = run(Case());
    exe_new_map();
    int32_t v = 0;
    TK_CHECK(civ4cef::latitude::lookup(0, &v));
    host_mod_unloaded(h, g_arena->mod.bytes);
    TK_CHECK(log_has("phase=map-watch unavailable reason=mod-dll-unloaded"));
    v = 777;
    TK_CHECK(!civ4cef::latitude::lookup(0, &v));
    TK_CHECK_EQ(v, 777);
    TK_CHECK(!civ4cef::latitude::process_core().armed);
    // The module still runs after the unload (the loader drops its hooks, not the module): the watch check turned it off.
    TK_CHECK(host_module(h, "c2c-latitude")->state == HostModState::Running);
    TK_CHECK(log_has("module=c2c-latitude latitude-rows map-watch=unavailable after=announce treated=pass-through"));
}

// The map watch is registered after the detour, so module_init itself must fail: the loader then never applies the detour.
void test_a_refused_map_watch_applies_nothing() {
    Case c;
    c.no_watch = true;
    Host* h = run(c);
    TK_CHECK_EQ(log_count("disabling reason=map-watch-refused"), 1u);
    TK_CHECK(host_module(h, "c2c-latitude")->state == HostModState::Disabled);
    TK_CHECK(!log_has("reverted undone=1"));
    check_runs_unmodified_and_silent(h, nullptr);
}

}  // namespace

int main() {
    TK_RUN(test_the_matching_mod_runs_as_before);
    TK_RUN(test_another_mod_stands_the_adapter_down);
    TK_RUN(test_the_unmodded_game_stands_the_adapter_down);
    TK_RUN(test_an_unknown_active_mod_stands_the_adapter_down);
    TK_RUN(test_a_verified_plan_runs_and_announces_the_capability);
    TK_RUN(test_a_dll_of_any_identity_starts_the_adapter_and_logs_unread);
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
    TK_RUN(test_a_new_game_reads_when_only_the_entry_module_is_imported);
    TK_RUN(test_a_new_game_before_either_marker_is_inert_and_reads_nothing);
    TK_RUN(test_a_new_game_gets_its_own_verdict);
    TK_RUN(test_a_missing_map_stands_the_adapter_down);
    TK_RUN(test_a_missing_entry_stands_the_adapter_down);
    TK_RUN(test_a_window_that_does_not_verify_stands_the_adapter_down);
    TK_RUN(test_a_refused_map_watch_applies_nothing);
    TK_RUN(test_a_mismatched_field_stands_the_adapter_down);
    TK_RUN(test_no_mod_dll_at_all_is_said_at_exit_with_the_notice);
    TK_RUN(test_a_loader_without_the_python_bridge_disables_the_module_and_writes_nothing);
    TK_RUN(test_a_never_published_bridge_means_the_game_cannot_answer_and_the_module_stays_inert);
    TK_RUN(test_the_host_reads_back_a_gamestate_derived_descriptor_with_the_session_gate_need);
    TK_RUN(test_the_capability_is_live_only_while_the_module_runs_and_is_active);
    TK_RUN(test_a_disable_while_inert_leaves_no_capability);
    TK_RUN(test_a_held_slot_withholds_the_capability_and_passes_through);
    TK_RUN(test_a_watch_withdrawn_after_announce_turns_lookups_to_pass_through);
    TK_RUN(test_a_watch_dropped_with_the_mod_dll_turns_lookups_to_pass_through);
    return tk_finish();
}

// tests/latitude/test_install.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of lib/latitude/host.cpp: that `install` registers one handler with the
//          loader's map watch and announces nothing; that `announce` (at `gamedll-ready`) announces `latitude-rows/1` only
//          while `map_state` says ON, and otherwise logs one line, marks the core dead and leaves the module running; that the
//          handler runs the state machine on the loader's events (clear at RESET and INIT_BEGIN, the gate before the exe's
//          init, read at INIT_END with no data and at a load's READY, never at RESET); that the detour's lookup answers from
//          the cache, and asks `map_state` first when it would apply a band (a watch withdrawn after the announcement marks
//          the core dead; a risen `missed` clears it, there or at the next event); that shutdown withdraws the capability; and the refusals (a HostApi without the Python bridge or the
//          map watch, a refused registration, a refused capability). Driven through a fake HostApi that records the
//          registration and a fake exe whose calls the fake loader turns into events, in the order the loader's wrappers
//          make them (the event before init and reset run, after init and setupGraphical returned).
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <string.h>

#include "lib/latitude/latitude.h"
#include "tests/fixkit/fakehost.h"
#include "tests/latitude/fake_bridge.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef::latitude;

namespace {

// The fake exe's side: the real CvMap calls the loader's wrappers forward to, counting calls and noting the order against
// the scripted game's own counters.
struct FakeExe {
    uint32_t init_calls = 0;
    uint32_t reset_calls = 0;
    uint32_t setup_calls = 0;
    uint32_t info_calls_seen_in_init = 0;   // map_info calls at the moment the original init ran
    uint32_t gate_calls_seen_in_init = 0;   // session_gate calls at the moment the original init ran (FIX-002 item 4: before it)
    uint32_t gate_calls_seen_in_reset = 0;
    uint32_t gate_calls_seen_in_setup = 0;
    uint32_t info_calls_seen_in_reset = 0;
    uint32_t info_calls_seen_in_setup = 0;
    bool     lookup_whole_in_init = false;  // lookup answered false while the original init ran (cache cleared first)
    ScriptedGame* game = nullptr;
};
FakeExe g_exe;

void original_init() {
    ++g_exe.init_calls;
    g_exe.info_calls_seen_in_init = g_exe.game->info_calls;
    g_exe.gate_calls_seen_in_init = g_exe.game->gate_calls;
    int32_t v;
    g_exe.lookup_whole_in_init = !civ4cef::latitude::lookup(5, &v);
}
void original_reset() {
    ++g_exe.reset_calls;
    g_exe.info_calls_seen_in_reset = g_exe.game->info_calls;
    g_exe.gate_calls_seen_in_reset = g_exe.game->gate_calls;
}
void original_setup() {
    ++g_exe.setup_calls;
    g_exe.info_calls_seen_in_setup = g_exe.game->info_calls;
    g_exe.gate_calls_seen_in_setup = g_exe.game->gate_calls;
}

// The loader's side of the fake HostApi, over the fixkit fake (which records the map handler and delivers the events): it
// records capabilities and gives the game's scripted answers to the Python bridge.
struct LatHost : FakeHost {
    ScriptedGame game;
    char       capability[64] = {};
    uint32_t   capability_sets = 0;
    uint32_t   capability_withdraws = 0;
    CivmlStatus capability_status = CIVML_OK;

    LatHost() {
        api.capability_set = &LatHost::set_fn;
        api.capability_withdraw = &LatHost::withdraw_fn;
        api.mapscript_call = &LatHost::call_fn;
        api.map_info = &LatHost::info_fn;
        api.session_gate = &LatHost::gate_fn;
        g_exe = FakeExe();
        g_exe.game = &game;
    }

    static LatHost* of(CivmlModule* m) { return static_cast<LatHost*>(reinterpret_cast<FakeHost*>(m)); }

    // The exe's three calls, through the loader's wrappers (civ4-mod-loader core/modhost.cpp map_*_wrapper).
    void exe_init(void* data) {
        map_event(CIVML_MAP_EV_INIT_BEGIN, data != nullptr);
        original_init();
        map_event(CIVML_MAP_EV_INIT_END, data != nullptr);
    }
    void exe_reset(void* data) {
        map_event(CIVML_MAP_EV_RESET, data != nullptr);
        original_reset();
    }
    void exe_setup() {
        original_setup();
        map_event(CIVML_MAP_EV_READY);
    }
    // install, then the `gamedll-ready` announcement, as an adapter does
    CivmlStatus install_and_announce(FormulaKind kind, const char** failed = nullptr) {
        const CivmlStatus s = install(handle(), &api, kind, failed);
        return s != CIVML_OK ? s : announce(handle(), &api, failed);
    }

    static CivmlStatus CIVML_CDECL set_fn(CivmlModule* self, const char* id, uint32_t flags, int32_t) {
        LatHost* h = of(self);
        ++h->capability_sets;
        if (flags != 0 || h->capability_status != CIVML_OK) {
            return h->capability_status != CIVML_OK ? h->capability_status : CIVML_ERR_ARGUMENT;
        }
        strncpy(h->capability, id, sizeof h->capability - 1);
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL withdraw_fn(CivmlModule* self, const char* id) {
        LatHost* h = of(self);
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
    static CivmlStatus CIVML_CDECL gate_fn(CivmlModule* self, uint32_t* verdict, uint32_t* kind) {
        if (kind != nullptr) {
            *kind = CIVML_SESSION_UNKNOWN;  // the core passes no kind slot; a loader accepts null
        }
        return ScriptedGame::gate_fn(&of(self)->game, verdict);
    }
    static CivmlStatus CIVML_CDECL info_fn(CivmlModule* self, CivmlMapInfo* out) {
        return ScriptedGame::map_info_fn(&of(self)->game, out);
    }
};

}  // namespace

static void test_install_registers_one_map_handler_and_announce_announces_the_capability() {
    LatHost h;
    const char* failed = "x";
    TK_CHECK_EQ(install(h.handle(), &h.api, kSignedMinutes, &failed), CIVML_OK);
    TK_CHECK(failed == nullptr);
    TK_CHECK_EQ(h.map_watch_calls, 1u);
    TK_CHECK(h.map_fn == &on_map_event);
    TK_CHECK_EQ(h.hook_calls, 0u);          // no patch, detour or interposition of its own: the exe's slots are the loader's
    TK_CHECK_EQ(h.capability_sets, 0u);     // install announces nothing
    TK_CHECK_EQ(h.map_state_calls, 0u);
    failed = "x";
    TK_CHECK_EQ(announce(h.handle(), &h.api, &failed), CIVML_OK);
    TK_CHECK(failed == nullptr);
    TK_CHECK_EQ(h.map_state_calls, 1u);     // the watch was asked first
    TK_CHECK(strcmp(h.capability, "latitude-rows/1") == 0);
    TK_CHECK(strcmp(kCapabilityId, "latitude-rows/1") == 0);
    TK_CHECK(process_core().armed);
    shutdown(h.handle(), &h.api);
}

// The watch not ON at `gamedll-ready`: nothing announced, one WARN line, the core dead (every row passes through), the module
// not disabled (CIVML_OK, no failed word), and an event that still arrived changes nothing.
static void test_announce_withholds_the_capability_unless_the_watch_is_on() {
    const uint32_t states[] = {CIVML_MAPWATCH_PENDING, CIVML_MAPWATCH_UNAVAILABLE, 0u};
    const char* words[] = {"map-watch=pending", "map-watch=unavailable", "map-watch=unknown"};
    for (uint32_t i = 0; i < 3; ++i) {
        LatHost h;
        h.game.declare(0, 63);
        h.map_watch_state = states[i];
        TK_CHECK_EQ(install(h.handle(), &h.api, kSignedMinutes, nullptr), CIVML_OK);
        const char* failed = "x";
        TK_CHECK_EQ(announce(h.handle(), &h.api, &failed), CIVML_OK);
        TK_CHECK(failed == nullptr);
        TK_CHECK_EQ(h.capability_sets, 0u);
        TK_CHECK_EQ(h.disable_calls, 0u);
        TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
        TK_CHECK(h.logged(words[i]));
        TK_CHECK(h.logged("capability=withheld treated=pass-through"));
        TK_CHECK(!process_core().armed);
        h.exe_init(nullptr);
        h.exe_setup();
        TK_CHECK_EQ(h.game.calls(), 0u);
        int32_t v = 0;
        TK_CHECK(!lookup(31, &v));
        shutdown(h.handle(), &h.api);
    }
    LatHost r;   // a refused map_state call is read the same way, with its status
    r.map_state_status = CIVML_ERR_DISABLED;
    TK_CHECK_EQ(install(r.handle(), &r.api, kSignedMinutes, nullptr), CIVML_OK);
    TK_CHECK_EQ(announce(r.handle(), &r.api, nullptr), CIVML_OK);
    TK_CHECK(r.logged("latitude-rows map-watch=unknown status=11 capability=withheld"));
    TK_CHECK_EQ(r.capability_sets, 0u);
    shutdown(r.handle(), &r.api);
}

static void test_a_refused_registration_fails_the_install_and_announces_nothing() {
    LatHost h;
    h.map_watch_status = CIVML_ERR_PHASE;
    const char* failed = nullptr;
    TK_CHECK_EQ(install(h.handle(), &h.api, kSignedMinutes, &failed), CIVML_ERR_PHASE);
    TK_CHECK(failed != nullptr && strcmp(failed, "map_watch") == 0);
    TK_CHECK(announce(h.handle(), &h.api, &failed) != CIVML_OK);   // nothing to announce for a core that was not installed
    TK_CHECK_EQ(h.capability_sets, 0u);
    TK_CHECK_EQ(h.capability[0], '\0');
    int32_t v;
    TK_CHECK(!lookup(5, &v));  // the failed install left a core that passes everything through
}

static void test_a_refused_capability_fails_the_announcement() {
    LatHost h;
    h.capability_status = CIVML_ERR_CONFLICT;
    const char* failed = nullptr;
    TK_CHECK_EQ(install(h.handle(), &h.api, kSignedMinutes, &failed), CIVML_OK);
    TK_CHECK_EQ(announce(h.handle(), &h.api, &failed), CIVML_ERR_CONFLICT);
    TK_CHECK(strcmp(failed, "capability") == 0);
    TK_CHECK_EQ(h.capability[0], '\0');
    TK_CHECK(!process_core().armed);
}

static void test_a_host_api_without_the_bridge_or_the_watch_is_refused_before_anything_is_registered() {
    LatHost h;
    h.api.struct_size = static_cast<uint32_t>(offsetof(CivmlHostApi, capability_set));  // a table cut before `capability_set`
    TK_CHECK(!bridge_available(&h.api));
    const char* failed = nullptr;
    TK_CHECK(install(h.handle(), &h.api, kSignedMinutes, &failed) != CIVML_OK);
    TK_CHECK_EQ(h.map_watch_calls, 0u);
    TK_CHECK_EQ(h.capability_sets, 0u);

    LatHost k;
    k.api.map_info = nullptr;
    TK_CHECK(!bridge_available(&k.api));
    LatHost m;
    m.api.mapscript_call = nullptr;
    TK_CHECK(!bridge_available(&m.api));
    LatHost g;
    g.api.session_gate = nullptr;
    TK_CHECK(!bridge_available(&g.api));  // a table without the gate function
    LatHost w;
    w.api.map_watch = nullptr;
    TK_CHECK(!bridge_available(&w.api));
    LatHost st;
    st.api.map_state = nullptr;
    TK_CHECK(!bridge_available(&st.api));
    LatHost o;
    o.api.struct_size = static_cast<uint32_t>(offsetof(CivmlHostApi, map_watch));  // a 1.2 table: no map watch
    TK_CHECK(!bridge_available(&o.api));
    TK_CHECK(install(o.handle(), &o.api, kSignedMinutes, nullptr) != CIVML_OK);
    TK_CHECK_EQ(o.map_watch_calls, 0u);
    LatHost q;
    q.api.struct_size = static_cast<uint32_t>(offsetof(CivmlHostApi, map_state));  // map_watch but no map_state field
    TK_CHECK(!bridge_available(&q.api));
    LatHost c;
    TK_CHECK(bridge_available(&c.api));
    c.api.interpose = nullptr;   // the library no longer needs the interposition primitive
    TK_CHECK(bridge_available(&c.api));
    TK_CHECK(!bridge_available(nullptr));
}

static void test_an_unknown_formula_kind_is_refused() {
    LatHost h;
    TK_CHECK(install(h.handle(), &h.api, static_cast<FormulaKind>(9), nullptr) != CIVML_OK);
    TK_CHECK_EQ(h.map_watch_calls, 0u);
}

// The handler ignores what it cannot read: a null event, a struct too short for its fields, an event number it does not know.
static void test_the_handler_ignores_what_it_cannot_read() {
    LatHost h;
    h.game.declare(0, 63);
    TK_CHECK_EQ(h.install_and_announce(kSignedMinutes), CIVML_OK);
    on_map_event(h.handle(), nullptr);
    CivmlMapEvent e = {};
    e.struct_size = 12;   // `flags` would lie outside
    e.event = CIVML_MAP_EV_READY;
    e.origin = CIVML_MAP_ORIGIN_LOAD;
    on_map_event(h.handle(), &e);
    e.struct_size = sizeof e;
    e.event = 99;
    on_map_event(h.handle(), &e);
    e.event = CIVML_MAP_EV_READY;
    e.origin = CIVML_MAP_ORIGIN_NONE;   // the loader sends no READY with origin NONE
    on_map_event(h.handle(), &e);
    TK_CHECK_EQ(h.game.calls(), 0u);
    TK_CHECK_EQ(process_core().phase, kPhaseIdle);
    shutdown(h.handle(), &h.api);
}

static void test_a_new_map_through_the_map_events() {
    LatHost h;
    h.game.declare(0, 63);
    TK_CHECK_EQ(h.install_and_announce(kSignedMinutes), CIVML_OK);

    h.exe_init(nullptr);
    TK_CHECK_EQ(g_exe.init_calls, 1u);
    TK_CHECK_EQ(g_exe.info_calls_seen_in_init, 0u);  // no read before the original ran
    TK_CHECK(g_exe.lookup_whole_in_init);            // and the cache was cleared when it ran
    TK_CHECK_EQ(g_exe.gate_calls_seen_in_init, 1u);  // the gate was asked BEFORE the original init ran (every map-script hook sees it)
    TK_CHECK_EQ(h.game.gate_calls, 1u);              // and the post-call reuses that verdict
    TK_CHECK_EQ(h.game.info_calls, 1u);              // the read came after it
    int32_t v = 0;
    TK_CHECK(lookup(31, &v));
    TK_CHECK_EQ(v, -86);
    TK_CHECK(process_core().cache.has_band);

    h.exe_setup();
    TK_CHECK_EQ(g_exe.setup_calls, 1u);
    TK_CHECK_EQ(g_exe.info_calls_seen_in_setup, 1u);  // the check read followed the original
    TK_CHECK_EQ(h.game.info_calls, 2u);
    TK_CHECK_EQ(h.game.gate_calls, 1u);               // setupGraphical-post reused the verdict
    shutdown(h.handle(), &h.api);
}

static void test_an_inert_verdict_through_the_map_events_reads_nothing_and_passes_every_row_through() {
    LatHost h;
    h.game.declare(0, 63);
    h.game.gate_verdict = CIVML_GATE_INERT;
    TK_CHECK_EQ(h.install_and_announce(kSignedMinutes), CIVML_OK);
    TK_CHECK(strcmp(h.capability, "latitude-rows/1") == 0);  // the capability is the loader's to hide, not the adapter's

    h.exe_init(nullptr);  // a new map
    h.exe_setup();
    TK_CHECK_EQ(h.game.gate_calls, 1u);
    TK_CHECK_EQ(h.game.calls(), 0u);
    int32_t v = 0;
    for (int32_t row = 0; row < 64; ++row) {
        TK_CHECK(!lookup(row, &v));
    }

    h.exe_reset(&h);  // a warm load of a network game: the teardown of the game in force, then the load's setupGraphical
    h.exe_setup();
    TK_CHECK_EQ(h.game.gate_calls, 2u);
    TK_CHECK_EQ(h.game.calls(), 0u);
    TK_CHECK(!lookup(31, &v));

    h.game.gate_verdict = CIVML_GATE_ACTIVE;  // the next game is single player: the band applies again
    h.exe_init(nullptr);
    TK_CHECK(lookup(31, &v));
    TK_CHECK_EQ(v, -86);
    shutdown(h.handle(), &h.api);
}

// A cold load: the exe's first map call in the process is the load's setupGraphical (no init, no reset before it).
static void test_a_cold_load_through_the_map_events_reads_after_the_first_setup_graphical() {
    LatHost h;
    h.game.declare(0, 63);
    TK_CHECK_EQ(h.install_and_announce(kSignedMinutes), CIVML_OK);

    h.exe_setup();
    TK_CHECK_EQ(g_exe.setup_calls, 1u);
    TK_CHECK_EQ(g_exe.info_calls_seen_in_setup, 0u);  // the read followed the original
    TK_CHECK_EQ(g_exe.gate_calls_seen_in_setup, 0u);  // and so did the gate
    TK_CHECK_EQ(h.game.gate_calls, 1u);
    TK_CHECK_EQ(h.game.info_calls, 1u);
    TK_CHECK(h.logged("latitude-rows read origin=load outcome=band"));
    int32_t v = 0;
    TK_CHECK(lookup(31, &v));
    TK_CHECK_EQ(v, -86);
    shutdown(h.handle(), &h.api);
}

static void test_a_warm_load_through_the_map_events_reads_only_after_setup_graphical() {
    LatHost h;
    h.game.declare(0, 63);
    TK_CHECK_EQ(h.install_and_announce(kSignedMinutes), CIVML_OK);

    h.exe_reset(&h);  // the teardown of the game in force (it carries init data)
    TK_CHECK_EQ(g_exe.reset_calls, 1u);
    TK_CHECK_EQ(h.game.calls(), 0u);  // reset returned: nothing read
    int32_t v = 0;
    TK_CHECK(!lookup(31, &v));
    h.exe_setup();
    TK_CHECK_EQ(g_exe.info_calls_seen_in_setup, 0u);
    TK_CHECK_EQ(g_exe.gate_calls_seen_in_reset, 0u);  // a load asks at setupGraphical-post, not at the reset
    TK_CHECK_EQ(h.game.gate_calls, 1u);
    TK_CHECK_EQ(h.game.info_calls, 1u);
    TK_CHECK(lookup(31, &v));
    TK_CHECK_EQ(v, -86);
    shutdown(h.handle(), &h.api);
}

// A reset with no init data is a teardown too: it clears the band at once, reads nothing, and the next setupGraphical
// is a load.
static void test_a_reset_without_data_clears_a_band_and_the_next_setup_graphical_is_a_load() {
    LatHost h;
    h.game.declare(0, 63);
    TK_CHECK_EQ(h.install_and_announce(kPercentDegrees), CIVML_OK);
    h.exe_init(nullptr);
    h.exe_setup();
    int32_t v = 0;
    TK_CHECK(lookup(31, &v));
    TK_CHECK_EQ(v, 4);
    h.game.forget_calls();
    h.exe_reset(nullptr);
    TK_CHECK(!lookup(31, &v));
    TK_CHECK_EQ(h.game.calls(), 0u);
    TK_CHECK_EQ(g_exe.gate_calls_seen_in_reset, 0u);
    h.game.declare(10, 40);
    h.exe_setup();
    TK_CHECK_EQ(h.game.gate_calls, 1u);
    TK_CHECK_EQ(h.game.info_calls, 1u);
    TK_CHECK(h.logged("read origin=load outcome=band rows=10..40"));
    TK_CHECK(lookup(10, &v));
    TK_CHECK_EQ(v, 90);  // the new band's bottom row: abs(-90)
    TK_CHECK(lookup(31, &v));
    TK_CHECK(v != 4);     // no longer the earlier 0..63 band's value
    shutdown(h.handle(), &h.api);
}

static void test_shutdown_withdraws_the_capability_and_passes_through() {
    LatHost h;
    h.game.declare(0, 63);
    TK_CHECK_EQ(h.install_and_announce(kSignedMinutes), CIVML_OK);
    h.exe_init(nullptr);
    int32_t v = 0;
    TK_CHECK(lookup(31, &v));
    shutdown(h.handle(), &h.api);
    TK_CHECK_EQ(h.capability_withdraws, 1u);
    TK_CHECK_EQ(h.capability[0], '\0');
    TK_CHECK(!lookup(31, &v));
    // an event that still reaches the handler (a delivery in flight as the module stops) reads nothing
    h.game.forget_calls();
    h.exe_init(nullptr);
    h.exe_setup();
    TK_CHECK_EQ(h.game.calls(), 0u);
    // The core is dead, not torn down: process_core() reports an unarmed whole-grid core (no stale band shown), and the
    // handler asked nothing of the bridge (the check above) and did not advance the dead core's state.
    TK_CHECK(!process_core().armed);
    TK_CHECK(!process_core().cache.has_band);
    TK_CHECK_EQ(process_core().reads, 0u);
    shutdown(h.handle(), &h.api);  // twice is harmless
    shutdown(h.handle(), nullptr);
    TK_CHECK(!process_core().armed);
    // A second install in the same process starts clean: nothing of the last game's band comes back to life. (The fake forgets
    // the first registration, as a loader does for a module that was shut down and started again.)
    h.map_fn = nullptr;
    TK_CHECK_EQ(h.install_and_announce(kSignedMinutes), CIVML_OK);
    TK_CHECK(process_core().armed);
    TK_CHECK(!process_core().cache.has_band);
    TK_CHECK_EQ(process_core().reads, 0u);
    TK_CHECK(!lookup(31, &v));
    shutdown(h.handle(), &h.api);
}

// The watch check of the lookup path (FIX-002 item 4, owner decision 2026-12-15): a lookup that would apply a band asks
// map_state first; a lookup that passes through anyway asks nothing. A watch withdrawn after the capability was announced
// (the loader's `slot-foreign` or `mod-dll-unloaded`) marks the core dead with one WARN line, and every lookup after it
// passes through, events included.
static void test_a_watch_withdrawn_after_announce_makes_every_lookup_pass_through() {
    const uint32_t states[] = {CIVML_MAPWATCH_UNAVAILABLE, CIVML_MAPWATCH_PENDING, 0u};
    const char* words[] = {"map-watch=unavailable after", "map-watch=pending after", "map-watch=unknown after"};
    for (uint32_t i = 0; i < 3; ++i) {
        LatHost h;
        h.game.declare(0, 63);
        TK_CHECK_EQ(h.install_and_announce(kSignedMinutes), CIVML_OK);
        TK_CHECK(strcmp(h.capability, "latitude-rows/1") == 0);
        const uint32_t asked = h.map_state_calls;
        int32_t v = 0;
        TK_CHECK(!lookup(31, &v));                    // no game yet: passes through and asks nothing
        TK_CHECK_EQ(h.map_state_calls, asked);
        h.exe_init(nullptr);
        h.exe_setup();
        TK_CHECK(lookup(31, &v));                     // a band, and the watch was asked
        TK_CHECK_EQ(v, -86);
        TK_CHECK_EQ(h.map_state_calls, asked + 1u);
        h.map_watch_state = states[i];                // the loader withdraws the watch
        v = 777;
        for (int32_t row = 0; row < 136; ++row) {
            TK_CHECK(!lookup(row, &v));
        }
        TK_CHECK_EQ(v, 777);
        TK_CHECK_EQ(h.map_state_calls, asked + 2u);   // asked once: the core is dead after it
        TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
        TK_CHECK(h.logged("after=announce"));
        TK_CHECK(h.logged(words[i]));
        TK_CHECK(h.logged("treated=pass-through"));
        TK_CHECK(!process_core().armed);
        TK_CHECK_EQ(h.disable_calls, 0u);             // not disabled: inert
        h.game.forget_calls();
        h.map_watch_state = CIVML_MAPWATCH_ON;        // even an event that still arrives brings nothing back
        h.exe_init(nullptr);
        h.exe_setup();
        TK_CHECK_EQ(h.game.calls(), 0u);
        TK_CHECK(!lookup(31, &v));
        shutdown(h.handle(), &h.api);
    }
    LatHost r;   // a refused map_state call is read the same way, with its status
    r.game.declare(0, 63);
    TK_CHECK_EQ(r.install_and_announce(kSignedMinutes), CIVML_OK);
    r.exe_init(nullptr);
    r.exe_setup();
    r.map_state_status = CIVML_ERR_DISABLED;
    int32_t v = 0;
    TK_CHECK(!lookup(31, &v));
    TK_CHECK(r.logged("latitude-rows map-watch=unknown status=11 after=announce treated=pass-through"));
    TK_CHECK(!process_core().armed);
    shutdown(r.handle(), &r.api);
}

// `missed` through the fake loader: a lost load READY is caught at the first lookup that would apply the earlier game's
// band (one WARN line, whole grid), and a lost INIT_END at the READY the handler is given (the event's own `missed`).
static void test_a_risen_missed_counter_clears_at_the_lookup_and_at_the_next_event() {
    LatHost h;
    h.game.declare(0, 63);
    h.map_missed = 3;   // events missed before gamedll-ready concern no game the core has seen
    TK_CHECK_EQ(h.install_and_announce(kSignedMinutes), CIVML_OK);
    TK_CHECK_EQ(process_core().seen_missed, 3u);
    h.exe_init(nullptr);
    h.exe_setup();
    int32_t v = 0;
    TK_CHECK(lookup(31, &v));
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 0u);
    // A load whose READY the loader could not deliver: classified, counted, not handed to the handler.
    ++h.map_missed;
    ++h.map_loads;
    ++h.map_game;
    h.game.forget_calls();
    v = 777;
    TK_CHECK(!lookup(31, &v));
    TK_CHECK_EQ(v, 777);
    TK_CHECK(h.logged("latitude-rows missed-event missed=4 seen=3 treated=whole-grid"));
    TK_CHECK(!lookup(0, &v));                   // whole grid now: passes through without asking again
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
    TK_CHECK(process_core().armed);             // not dead: the next delivered event steps it
    TK_CHECK_EQ(h.game.calls(), 0u);
    h.exe_init(nullptr);
    h.exe_setup();
    TK_CHECK(lookup(31, &v));                   // the next game is read as usual
    TK_CHECK_EQ(v, -86);
    // A new map whose INIT_END is lost: INIT_BEGIN delivered, INIT_END counted and not delivered, READY delivered with the
    // risen counter. The handler clears first: whole grid, no read.
    h.game.forget_calls();
    h.map_event(CIVML_MAP_EV_INIT_BEGIN);
    original_init();
    ++h.map_missed;                             // INIT_END: not delivered
    h.exe_setup();
    TK_CHECK(h.logged("latitude-rows missed-event missed=5 seen=4 treated=whole-grid"));
    TK_CHECK(h.logged("latitude-rows missed-start origin=new-map treated=whole-grid"));
    TK_CHECK_EQ(h.game.info_calls, 0u);
    TK_CHECK(!lookup(31, &v));
    shutdown(h.handle(), &h.api);
}

int main() {
    TK_RUN(test_install_registers_one_map_handler_and_announce_announces_the_capability);
    TK_RUN(test_announce_withholds_the_capability_unless_the_watch_is_on);
    TK_RUN(test_a_refused_registration_fails_the_install_and_announces_nothing);
    TK_RUN(test_a_refused_capability_fails_the_announcement);
    TK_RUN(test_a_host_api_without_the_bridge_or_the_watch_is_refused_before_anything_is_registered);
    TK_RUN(test_an_unknown_formula_kind_is_refused);
    TK_RUN(test_the_handler_ignores_what_it_cannot_read);
    TK_RUN(test_a_new_map_through_the_map_events);
    TK_RUN(test_an_inert_verdict_through_the_map_events_reads_nothing_and_passes_every_row_through);
    TK_RUN(test_a_cold_load_through_the_map_events_reads_after_the_first_setup_graphical);
    TK_RUN(test_a_warm_load_through_the_map_events_reads_only_after_setup_graphical);
    TK_RUN(test_a_reset_without_data_clears_a_band_and_the_next_setup_graphical_is_a_load);
    TK_RUN(test_shutdown_withdraws_the_capability_and_passes_through);
    TK_RUN(test_a_watch_withdrawn_after_announce_makes_every_lookup_pass_through);
    TK_RUN(test_a_risen_missed_counter_clears_at_the_lookup_and_at_the_next_event);
    return tk_finish();
}

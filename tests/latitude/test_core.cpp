// tests/latitude/test_core.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of lib/latitude/core.cpp: the per-map row cache and its state
//          machine (FIX-002 Decision item 4): what is cleared when, what is read when, the check read, every outcome
//          of a read and its log line, the maps that ignore the rows, and the lookup the adapter's detour makes,
//          against a scripted bridge. Expected values are hand-worked or taken from tests/latitude/golden.inc's
//          independent oracle (one row of each kind is cross-checked here against it).
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <string.h>

#include "lib/latitude/latitude.h"
#include "tests/latitude/fake_bridge.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef::latitude;

namespace {

// A new map as the exe drives it: init (no init data), then setupGraphical.
void new_map_to_init_post(Core* c) {
    c->on_pre_init(false);
    c->on_post_init(false);
}

// The expected values over band 0..63 on -90..90 (tests/latitude/golden.inc, config 1): row 31 and the top row.
constexpr int32_t kMin31 = -86, kMinTop = 5400, kDeg31 = 4, kDegTop = 86;

}  // namespace

static void test_a_fresh_core_is_whole_grid_and_asks_nothing() {
    ScriptedGame g;
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    int32_t v = 12345;
    TK_CHECK(!c.lookup(10, &v));
    TK_CHECK_EQ(v, 12345);
    TK_CHECK_EQ(g.calls(), 0u);
}

static void test_a_core_never_armed_does_nothing() {
    Core c = Core();
    int32_t v = 0;
    c.on_pre_init(false);
    c.on_post_init(false);
    ready(&c);
    TK_CHECK(!c.lookup(3, &v));
}

// The lookup honours the gate's verdict by itself, not only through a cache the clearing emptied: a band that is held
// while the core is inert answers nothing, and the same band answers again when the verdict is active.
static void test_a_held_band_is_not_answered_while_the_core_is_inert() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    c.on_pre_init(false);
    c.on_post_init(false);
    ready(&c);
    int32_t v = 0;
    TK_CHECK(c.cache.has_band);
    TK_CHECK(c.active);
    TK_CHECK(c.lookup(31, &v));
    TK_CHECK_EQ(v, -86);
    c.active = false;
    TK_CHECK(c.cache.has_band);
    v = 1234;
    TK_CHECK(!c.lookup(31, &v));
    TK_CHECK_EQ(v, 1234);  // nothing written
    c.active = true;
    TK_CHECK(c.lookup(31, &v));
}

static void test_a_new_map_reads_at_init_post_and_checks_at_setup_graphical() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);

    c.on_pre_init(false);
    TK_CHECK_EQ(g.calls(), 0u);  // nothing is read before the original init runs
    int32_t v = 0;
    TK_CHECK(!c.lookup(31, &v));  // whole grid until the pull
    c.on_post_init(false);
    TK_CHECK_EQ(g.info_calls, 1u);
    TK_CHECK_EQ(g.bottom_calls, 1u);
    TK_CHECK_EQ(g.top_calls, 1u);
    TK_CHECK(g.logged("read origin=new-map outcome=band rows=0..63 grid=96x136 wrap=00 lat=-90..90 kind=signed-minutes"));
    TK_CHECK(g.logged("pending-lookups=1"));  // the one lookup above was made while the read was due
    TK_CHECK_EQ(g.line_count, 1u);

    TK_CHECK(c.lookup(31, &v));
    TK_CHECK_EQ(v, kMin31);
    TK_CHECK(c.lookup(63, &v));
    TK_CHECK_EQ(v, kMinTop);

    ready(&c);  // the check: a second read, silent when it agrees
    TK_CHECK_EQ(g.info_calls, 2u);
    TK_CHECK_EQ(g.bottom_calls, 2u);
    TK_CHECK_EQ(g.top_calls, 2u);
    TK_CHECK_EQ(g.line_count, 1u);
    TK_CHECK(c.lookup(31, &v));
    TK_CHECK_EQ(v, kMin31);
    TK_CHECK_EQ(c.reads, 2u);
    TK_CHECK(c.phase == kPhaseDone);  // a further setupGraphical would be a load (test_a_setup_graphical_after_a_finished_map_is_a_load)
}

static void test_the_percent_degrees_kind_serves_its_own_values() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kPercentDegrees);
    new_map_to_init_post(&c);
    int32_t v = 0;
    TK_CHECK(c.lookup(31, &v));
    TK_CHECK_EQ(v, kDeg31);
    TK_CHECK(c.lookup(63, &v));
    TK_CHECK_EQ(v, kDegTop);
    TK_CHECK(c.lookup(-5, &v));  // past the bottom pole: the nearest band end
    TK_CHECK_EQ(v, 90);
    TK_CHECK(c.lookup(120, &v));  // past the top pole
    TK_CHECK_EQ(v, kDegTop);
    TK_CHECK(g.logged("kind=percent-degrees"));
}

static void test_the_clamp_past_the_poles_in_signed_minutes() {
    ScriptedGame g;
    g.declare(5, 70);
    g.info.top_latitude = 80;
    g.info.bottom_latitude = -80;
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    int32_t lo = 0, hi = 0, v = 0;
    TK_CHECK(c.lookup(5, &lo));
    TK_CHECK_EQ(lo, -4800);
    TK_CHECK(c.lookup(70, &hi));
    TK_CHECK_EQ(hi, 4800);
    const int32_t below[] = {0, 1, 4};
    for (int32_t row : below) {
        TK_CHECK(c.lookup(row, &v));
        TK_CHECK_EQ(v, lo);
    }
    const int32_t above[] = {71, 100, 135};
    for (int32_t row : above) {
        TK_CHECK(c.lookup(row, &v));
        TK_CHECK_EQ(v, hi);
    }
}

static void test_a_check_that_differs_is_logged_and_the_generation_answer_kept() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    g.declare(0, 87);  // the map script now answers differently
    g.forget_calls();
    ready(&c);
    TK_CHECK_EQ(g.lines_at(CIVML_LOG_WARN), 1u);
    TK_CHECK(g.logged("check-mismatch kept=generation gen-rows=0..63 now-rows=0..87"));
    int32_t v = 0;
    TK_CHECK(c.lookup(63, &v));
    TK_CHECK_EQ(v, kMinTop);  // still the 0..63 band
}

static void test_a_check_that_agrees_but_for_the_grid_is_a_mismatch() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    g.info.grid_height = 140;
    g.forget_calls();
    ready(&c);
    TK_CHECK(g.logged("check-mismatch"));
}

// A warm load as the exe drives it: the game in force is torn down by an exe reset (quit to the menu, or leaving it
// to load another save), the DLL reads the save unseen, and the exe calls setupGraphical.
static void test_a_warm_load_after_a_teardown_reads_at_setup_graphical_only() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);  // a map is in force first
    ready(&c);
    int32_t v = 0;
    TK_CHECK(c.lookup(31, &v));
    g.forget_calls();

    c.on_pre_reset();  // the teardown: the cache is cleared at once
    TK_CHECK(c.phase == kPhaseIdle);
    TK_CHECK(!c.lookup(31, &v));
    TK_CHECK_EQ(g.calls(), 0u);  // and nothing is read when reset returns (there is no post-reset step)
    TK_CHECK_EQ(g.gate_calls, 0u);
    TK_CHECK(!c.lookup(31, &v));
    ready(&c);  // the first point the loaded map is in place
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK_EQ(g.info_calls, 1u);
    TK_CHECK_EQ(g.bottom_calls, 1u);
    TK_CHECK_EQ(g.top_calls, 1u);
    TK_CHECK(g.logged("latitude-rows read origin=load outcome=band rows=0..63"));
    TK_CHECK(g.logged("pending-lookups=2"));  // the two lookups made between the teardown and the read
    TK_CHECK_EQ(g.line_count, 1u);
    TK_CHECK(c.lookup(31, &v));
    TK_CHECK_EQ(v, kMin31);
}

static void test_a_load_with_no_lookup_between_logs_a_zero_count() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    c.on_pre_reset();
    ready(&c);
    TK_CHECK(g.logged("read origin=load"));
    TK_CHECK(g.logged("pending-lookups=0"));
}

// A cold load: the process launched straight into Load Game. The exe makes no init and no reset before the load's
// setupGraphical (latitude session sitting 1, L3); the load's own reset ran inside the game DLL.
static void test_a_cold_load_reads_at_the_first_setup_graphical() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    TK_CHECK(c.phase == kPhaseIdle);
    ready(&c);
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK(g.gate_seq < g.first_read_seq);
    TK_CHECK_EQ(g.info_calls, 1u);
    TK_CHECK_EQ(g.bottom_calls, 1u);
    TK_CHECK_EQ(g.top_calls, 1u);
    TK_CHECK(g.logged("latitude-rows read origin=load outcome=band rows=0..63"));
    TK_CHECK(g.logged("pending-lookups=0"));
    TK_CHECK_EQ(g.line_count, 1u);
    TK_CHECK(c.phase == kPhaseDone);
    int32_t v = 0;
    TK_CHECK(c.lookup(31, &v));
    TK_CHECK_EQ(v, kMin31);
    TK_CHECK(c.lookup(63, &v));
    TK_CHECK_EQ(v, kMinTop);
}

// The game DLL's own latitude lookups while it reads the save (before the exe's setupGraphical) are counted; the
// FIX-002 obligation "on a load the count must be zero" is then graded on this logged figure (its accepted-gap clause).
static void test_a_cold_load_counts_lookups_before_the_read() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    int32_t v = 4321;
    TK_CHECK(!c.lookup(3, &v));
    TK_CHECK(!c.lookup(4, &v));
    TK_CHECK_EQ(v, 4321);  // passed through: stock latitudes before the read
    TK_CHECK_EQ(c.pending_lookups, 2u);
    ready(&c);
    TK_CHECK(g.logged("read origin=load outcome=band"));
    TK_CHECK(g.logged("pending-lookups=2"));
    TK_CHECK_EQ(c.pending_lookups, 0u);
    TK_CHECK(c.lookup(5, &v));
    TK_CHECK_EQ(c.pending_lookups, 0u);  // a lookup after the read is not pending
}

// (a'): a setupGraphical that does not close a new map is a load, also from Done (a load with no exe teardown before
// it, or an exe setupGraphical on a map already loaded). The earlier rows are forgotten and the new map's are read.
static void test_a_setup_graphical_after_a_finished_map_is_a_load() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    ready(&c);  // the check: Done
    TK_CHECK(c.phase == kPhaseDone);
    g.declare(10, 40);  // the save read inside the DLL declares another band
    g.forget_calls();
    ready(&c);
    TK_CHECK_EQ(g.gate_calls, 1u);  // the gate is asked anew for the loaded game
    TK_CHECK_EQ(g.info_calls, 1u);
    TK_CHECK(g.logged("read origin=load outcome=band rows=10..40"));
    TK_CHECK(g.logged("pending-lookups=0"));  // the clearing from Done starts the count afresh
    int32_t v = 0;
    TK_CHECK(c.lookup(10, &v));
    TK_CHECK_EQ(v, -5400);
    TK_CHECK(c.lookup(40, &v));
    TK_CHECK_EQ(v, 5400);

    g.forget_calls();  // the same map again: the same rows (item 6), and a second visible origin=load line
    ready(&c);
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK(g.logged("read origin=load outcome=band rows=10..40"));
}

// From Done, a load whose gate says inert forgets the earlier band at once: nothing of the earlier game is served.
static void test_an_inert_load_from_a_finished_map_forgets_the_earlier_band() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    ready(&c);
    g.gate_verdict = CIVML_GATE_INERT;
    g.forget_calls();
    ready(&c);
    TK_CHECK_EQ(g.calls(), 0u);
    TK_CHECK(!c.cache.has_band);
    TK_CHECK(!c.active);
    int32_t v = 0;
    TK_CHECK(!c.lookup(31, &v));
    TK_CHECK(g.logged("latitude-rows inert origin=load pending-lookups=0"));
}

static void test_a_new_map_clears_the_earlier_band_before_anything_is_read() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    int32_t v = 0;
    TK_CHECK(c.lookup(10, &v));
    g.declare(-1, -1);
    c.on_pre_init(false);
    TK_CHECK(!c.lookup(10, &v));  // cleared at the exe's call, not at the next read
    c.on_post_init(false);
    TK_CHECK(!c.lookup(10, &v));  // the new map declares the whole grid
    TK_CHECK(!c.cache.has_band);
}

// ---- Start paths as the exe drives them (FIX-002 item 4) ------------------------------------
// Cold load and warm load: test_a_cold_load_reads_at_the_first_setup_graphical and
// test_a_warm_load_after_a_teardown_reads_at_setup_graphical_only above.

// New game (also Play Now and hotseat) on a fresh process: init with no data, the generation read, the check at
// setupGraphical, and no load read.
static void test_start_path_new_game_reads_at_generation_and_its_setup_graphical_is_no_load() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    c.on_pre_init(false);
    c.on_post_init(false);
    ready(&c);
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK_EQ(c.reads, 2u);  // generation and check
    TK_CHECK(g.logged("read origin=new-map outcome=band"));
    TK_CHECK(!g.logged("origin=load"));
    TK_CHECK_EQ(g.line_count, 1u);
    TK_CHECK(c.phase == kPhaseDone);
    int32_t v = 0;
    TK_CHECK(c.lookup(31, &v));
    TK_CHECK_EQ(v, kMin31);
}

// Regenerate: it runs wholly inside the game DLL, so the exe makes no map call and nothing fires. The cache of the
// game is kept and nothing is read or asked.
static void test_start_path_regenerate_triggers_nothing_and_keeps_the_cache() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    ready(&c);
    g.declare(5, 50);  // the regenerated map's script could answer anything: it is not asked
    g.forget_calls();
    int32_t v = 0;
    for (int32_t row = 0; row < 136; ++row) {  // the regeneration's own lookups
        TK_CHECK(c.lookup(row, &v));
    }
    TK_CHECK_EQ(g.calls(), 0u);
    TK_CHECK_EQ(g.gate_calls, 0u);
    TK_CHECK_EQ(g.line_count, 0u);
    TK_CHECK_EQ(c.pending_lookups, 0u);
    TK_CHECK(c.lookup(63, &v));
    TK_CHECK_EQ(v, kMinTop);  // still the game's 0..63 band
}

// World Builder file or scenario through init with data: decided at that init (whole grid, stock latitudes), no gate,
// and its setupGraphical reads nothing. Cold (fresh process) and after a game in force alike.
static void test_start_path_world_builder_keeps_the_whole_grid_and_reads_nothing() {
    for (int warm = 0; warm < 2; ++warm) {
        ScriptedGame g;
        g.declare(0, 63);
        Core c;
        c.init(g.bridge(), kSignedMinutes);
        if (warm != 0) {
            new_map_to_init_post(&c);
            ready(&c);
            c.on_pre_reset();  // the teardown of the game in force
            g.forget_calls();
        }
        int32_t v = 0;
        c.on_pre_init(true);
        TK_CHECK(c.phase == kPhaseAwaitSetup);
        TK_CHECK(!c.lookup(10, &v));
        c.on_post_init(true);
        ready(&c);
        TK_CHECK_EQ(g.gate_calls, 0u);
        TK_CHECK_EQ(g.calls(), 0u);
        TK_CHECK_EQ(g.line_count, 0u);
        TK_CHECK(c.phase == kPhaseDone);
        TK_CHECK(!c.lookup(10, &v));
    }
}

// A network load (cold here, and warm after a teardown): the gate says inert, nothing is read, and the core logs the
// inert line, so the load is visible in the log.
static void test_start_path_network_load_is_inert_and_logs_the_inert_line() {
    for (int warm = 0; warm < 2; ++warm) {
        ScriptedGame g;
        g.declare(0, 63);
        Core c;
        c.init(g.bridge(), kSignedMinutes);
        if (warm != 0) {
            new_map_to_init_post(&c);
            ready(&c);
            c.on_pre_reset();
            g.forget_calls();
        }
        g.gate_verdict = CIVML_GATE_INERT;
        ready(&c);
        TK_CHECK_EQ(g.gate_calls, 1u);
        TK_CHECK_EQ(g.calls(), 0u);
        TK_CHECK_EQ(c.reads, warm != 0 ? 2u : 0u);  // only the earlier new map's reads
        TK_CHECK(!c.active);
        TK_CHECK_EQ(g.line_count, 1u);
        TK_CHECK_EQ(g.lines_at(CIVML_LOG_INFO), 1u);
        TK_CHECK(g.logged("latitude-rows inert origin=load pending-lookups=0"));
        TK_CHECK(!g.logged("read origin=load"));
        int32_t v = 777;
        TK_CHECK(!c.lookup(31, &v));
        TK_CHECK_EQ(v, 777);
    }
}

// A teardown followed by a new game: the reset leaves Idle, and the new game's init takes the new-map path. Its
// setupGraphical is the check, never a load.
static void test_start_path_teardown_then_new_game_is_a_new_map_not_a_load() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    ready(&c);
    c.on_pre_reset();  // quit to the menu
    g.declare(10, 40);
    g.forget_calls();
    int32_t v = 0;
    TK_CHECK(!c.lookup(10, &v));  // the teardown forgot the band
    c.on_pre_init(false);
    c.on_post_init(false);
    ready(&c);
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK_EQ(g.info_calls, 2u);  // generation and check
    TK_CHECK(g.logged("read origin=new-map outcome=band rows=10..40"));
    TK_CHECK(g.logged("pending-lookups=0"));  // the init's clearing started the count afresh
    TK_CHECK(!g.logged("origin=load"));
    TK_CHECK_EQ(g.line_count, 1u);
    TK_CHECK(c.lookup(40, &v));
    TK_CHECK_EQ(v, 5400);
}

// An inert new map consumes its own setupGraphical: no load is read there, and the inert line is logged once.
static void test_an_inert_new_map_consumes_its_setup_graphical() {
    ScriptedGame g;
    g.declare(0, 63);
    g.gate_verdict = CIVML_GATE_INERT;
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    c.on_pre_init(false);
    TK_CHECK(c.phase == kPhaseAwaitSetup);
    c.on_post_init(false);
    ready(&c);
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK_EQ(g.calls(), 0u);
    TK_CHECK_EQ(g.line_count, 1u);
    TK_CHECK(g.logged("latitude-rows inert origin=new-map pending-lookups=0"));
    TK_CHECK(c.phase == kPhaseDone);
}

static void test_a_setup_graphical_after_a_new_maps_clearing_without_init_post_reads_nothing() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    c.on_pre_init(false);
    ready(&c);  // init's post never ran (a path not observed): no read at setupGraphical
    TK_CHECK_EQ(g.calls(), 0u);
}

static void test_the_whole_grid_declarations_are_silent() {
    {
        ScriptedGame g;
        g.declare(-1, -1);
        Core c;
        c.init(g.bridge(), kSignedMinutes);
        new_map_to_init_post(&c);
        TK_CHECK_EQ(g.lines_at(CIVML_LOG_WARN) + g.lines_at(CIVML_LOG_ERROR), 0u);
        TK_CHECK(!c.cache.has_band);
        TK_CHECK(c.cache.outcome == kWholeDeclared);
    }
    {
        ScriptedGame g;
        g.bottom_status = CIVML_ERR_NOT_FOUND;
        g.top_status = CIVML_ERR_NOT_FOUND;
        Core c;
        c.init(g.bridge(), kSignedMinutes);
        new_map_to_init_post(&c);
        TK_CHECK_EQ(g.lines_at(CIVML_LOG_WARN) + g.lines_at(CIVML_LOG_ERROR), 0u);
        TK_CHECK(c.cache.outcome == kWholeNoFunctions);
        int32_t v = 0;
        TK_CHECK(!c.lookup(4, &v));
    }
}

static void test_each_invalid_or_partial_answer_is_whole_grid_with_one_line() {
    struct Case {
        CivmlStatus bs;
        int32_t     bv;
        CivmlStatus ts;
        int32_t     tv;
        const char* word;
    };
    const Case cases[] = {
        {CIVML_OK, 0, CIVML_ERR_NOT_FOUND, 0, "outcome=partial"},
        {CIVML_ERR_NOT_FOUND, 0, CIVML_OK, 63, "outcome=partial"},
        {CIVML_OK, -1, CIVML_OK, 5, "outcome=invalid-pair"},
        {CIVML_OK, 9, CIVML_OK, 3, "outcome=invalid-pair"},
        {CIVML_OK, 4, CIVML_OK, 4, "outcome=invalid-pair"},
        {CIVML_OK, 0, CIVML_OK, 136, "outcome=invalid-pair"},
        {CIVML_OK, -2, CIVML_OK, 10, "outcome=invalid-pair"},
        {CIVML_ERR_PYTHON, 0, CIVML_OK, 63, "outcome=read-failed"},
        {CIVML_OK, 0, CIVML_ERR_PHASE, 63, "outcome=read-failed"},
    };
    for (const Case& k : cases) {
        ScriptedGame g;
        g.bottom_status = k.bs;
        g.bottom_value = k.bv;
        g.top_status = k.ts;
        g.top_value = k.tv;
        Core c;
        c.init(g.bridge(), kSignedMinutes);
        new_map_to_init_post(&c);
        TK_CHECK_EQ(g.line_count, 1u);
        TK_CHECK_EQ(g.lines_at(CIVML_LOG_WARN), 1u);
        TK_CHECK(g.logged(k.word));
        int32_t v = 0;
        TK_CHECK(!c.lookup(10, &v));
        // setupGraphical on that map adds no second line: the invalid ones are checked quietly and a failed read
        // is not checked at all.
        ready(&c);
        TK_CHECK_EQ(g.line_count, 1u);
        TK_CHECK(!c.lookup(10, &v));
    }
}

static void test_a_failed_generation_read_gets_no_check() {
    ScriptedGame g;
    g.declare(0, 63);
    g.bottom_status = CIVML_ERR_PYTHON;
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    TK_CHECK(c.phase == kPhaseAwaitSetup);
    const uint32_t reads_before = c.reads;
    ready(&c);  // the new map's own setupGraphical: no check, and not taken for a load
    TK_CHECK_EQ(c.reads, reads_before);
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK(!g.logged("origin=load"));
    TK_CHECK(c.phase == kPhaseDone);
}

static void test_a_map_info_failure_or_nonsense_is_a_failed_read() {
    {
        ScriptedGame g;
        g.declare(0, 63);
        g.info_status = CIVML_ERR_PHASE;
        Core c;
        c.init(g.bridge(), kSignedMinutes);
        new_map_to_init_post(&c);
        TK_CHECK_EQ(g.line_count, 1u);
        TK_CHECK(g.logged("step=map-info status=3"));
        TK_CHECK_EQ(g.bottom_calls, 0u);
        int32_t v = 0;
        TK_CHECK(!c.lookup(1, &v));
    }
    const int32_t heights[] = {0, -4, 16385};
    for (int32_t h : heights) {
        ScriptedGame g;
        g.declare(0, 63);
        g.info.grid_height = h;
        Core c;
        c.init(g.bridge(), kSignedMinutes);
        new_map_to_init_post(&c);
        TK_CHECK(g.logged("reason=out-of-range"));
        TK_CHECK_EQ(g.bottom_calls, 0u);
        int32_t v = 0;
        TK_CHECK(!c.lookup(1, &v));
    }
    {
        ScriptedGame g;  // a latitude no sane map has would overflow the formula's product: refused
        g.declare(0, 63);
        g.info.top_latitude = 361;
        Core c;
        c.init(g.bridge(), kSignedMinutes);
        new_map_to_init_post(&c);
        TK_CHECK(g.logged("reason=out-of-range"));
        int32_t v = 0;
        TK_CHECK(!c.lookup(1, &v));
    }
}

static void test_a_map_that_wraps_in_y_ignores_the_rows() {
    // Toroidal (wrap X and Y) and tilted axis (wrap Y only): the rows are not even asked, the lookup passes through.
    const int32_t wraps[2][2] = {{1, 1}, {0, 1}};
    for (const auto& w : wraps) {
        ScriptedGame g;
        g.declare(0, 63);
        g.info.wrap_x = w[0];
        g.info.wrap_y = w[1];
        Core c;
        c.init(g.bridge(), kSignedMinutes);
        new_map_to_init_post(&c);
        TK_CHECK_EQ(g.info_calls, 1u);
        TK_CHECK_EQ(g.bottom_calls, 0u);
        TK_CHECK_EQ(g.top_calls, 0u);
        TK_CHECK(c.cache.outcome == kWholeWrapped);
        TK_CHECK(!c.cache.has_band);
        int32_t v = 0;
        TK_CHECK(!c.lookup(31, &v));
        TK_CHECK_EQ(g.lines_at(CIVML_LOG_WARN), 0u);
    }
}

static void test_a_map_that_wraps_only_in_x_uses_the_rows() {
    ScriptedGame g;
    g.declare(0, 63);
    g.info.wrap_x = 1;
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    int32_t v = 0;
    TK_CHECK(c.lookup(63, &v));
    TK_CHECK_EQ(v, kMinTop);
    TK_CHECK(g.logged("wrap=10"));
}

static void test_top_and_bottom_latitude_come_from_the_map_not_from_the_rows() {
    ScriptedGame g;
    g.declare(0, 63);
    g.info.top_latitude = 60;
    g.info.bottom_latitude = 0;
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    int32_t v = 0;
    TK_CHECK(c.lookup(0, &v));
    TK_CHECK_EQ(v, 0);
    TK_CHECK(c.lookup(63, &v));
    TK_CHECK_EQ(v, 3600);
}

static void test_a_second_map_replaces_the_first() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    ready(&c);
    g.declare(10, 40);
    new_map_to_init_post(&c);
    int32_t v = 0;
    TK_CHECK(c.lookup(10, &v));
    TK_CHECK_EQ(v, -5400);
    TK_CHECK(c.lookup(40, &v));
    TK_CHECK_EQ(v, 5400);
    TK_CHECK_EQ(c.cache.bottom_row, 10);
}

// ---- The session gate (FIX-002 item 8) --------------------------------------------------------------------

static void test_the_gate_is_asked_in_the_pre_call_of_init_before_any_read_once_per_map() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    c.on_pre_init(false);
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK_EQ(g.calls(), 0u);  // asked before any read
    c.on_post_init(false);
    ready(&c);
    TK_CHECK_EQ(g.gate_calls, 1u);  // the init post-call, the check read and setupGraphical do not ask again
    TK_CHECK(g.gate_seq < g.first_read_seq);
    TK_CHECK_EQ(g.info_calls, 2u);  // the generation read and the check read
    int32_t v = 0;
    TK_CHECK(c.lookup(31, &v));
    TK_CHECK_EQ(g.gate_calls, 1u);  // the detour never asks
    new_map_to_init_post(&c);
    TK_CHECK_EQ(g.gate_calls, 2u);  // a new map asks anew
}

static void test_an_inert_gate_at_generation_reads_nothing_and_every_row_passes_through() {
    ScriptedGame g;
    g.declare(0, 63);
    g.gate_verdict = CIVML_GATE_INERT;
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    ready(&c);
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK_EQ(g.calls(), 0u);  // no map_info, no row function
    TK_CHECK_EQ(c.reads, 0u);
    TK_CHECK(!c.active);
    int32_t v = 777;
    for (int32_t row = 0; row < 136; ++row) {
        TK_CHECK(!c.lookup(row, &v));
    }
    TK_CHECK_EQ(v, 777);
    TK_CHECK_EQ(g.line_count, 1u);  // the inert line, at INFO (the loader logs the verdict itself)
    TK_CHECK_EQ(g.lines_at(CIVML_LOG_INFO), 1u);
    TK_CHECK(g.logged("latitude-rows inert origin=new-map pending-lookups=0"));
}

static void test_an_inert_gate_at_a_load_reads_nothing() {
    ScriptedGame g;
    g.declare(0, 63);
    g.gate_verdict = CIVML_GATE_INERT;
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    c.on_pre_reset();
    TK_CHECK_EQ(g.gate_calls, 0u);  // not from the reset's pre-call
    int32_t v = 0;
    TK_CHECK(!c.lookup(31, &v));  // a lookup during the save's read: counted, logged with the inert line
    ready(&c);
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK_EQ(g.calls(), 0u);
    TK_CHECK(g.logged("latitude-rows inert origin=load pending-lookups=1"));
    TK_CHECK_EQ(c.pending_lookups, 0u);
    TK_CHECK(!c.lookup(31, &v));
    TK_CHECK_EQ(c.pending_lookups, 0u);  // Done: no longer counted
    ready(&c);  // a second setupGraphical is read as a load again: asked anew, still inert, no read
    TK_CHECK_EQ(g.gate_calls, 2u);
    TK_CHECK_EQ(g.calls(), 0u);
}

static void test_an_active_gate_at_a_load_reads_as_before() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    c.on_pre_reset();
    ready(&c);
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK(g.gate_seq < g.first_read_seq);
    TK_CHECK(c.active);
    int32_t v = 0;
    TK_CHECK(c.lookup(31, &v));
    TK_CHECK_EQ(v, kMin31);
}

static void test_a_gate_error_is_inert_whatever_verdict_it_wrote() {
    ScriptedGame g;
    g.declare(0, 63);
    g.gate_status = CIVML_ERR_LOADER_LOCK;
    g.gate_verdict = CIVML_GATE_ACTIVE;  // a broken host: the status still wins
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    TK_CHECK_EQ(g.calls(), 0u);
    TK_CHECK(!c.active);
    int32_t v = 0;
    TK_CHECK(!c.lookup(31, &v));
    TK_CHECK(g.logged("gate-failed origin=new-map"));
    TK_CHECK(g.logged("treated=inert"));
    TK_CHECK(g.logged("latitude-rows inert origin=new-map"));
    g.forget_calls();
    c.on_pre_reset();
    ready(&c);
    TK_CHECK_EQ(g.calls(), 0u);
    TK_CHECK(g.logged("gate-failed origin=load"));
    TK_CHECK(g.logged("latitude-rows inert origin=load"));
    TK_CHECK_EQ(g.lines_at(CIVML_LOG_WARN), 1u);
    TK_CHECK_EQ(g.lines_at(CIVML_LOG_INFO), 1u);
}

static void test_a_verdict_other_than_active_is_inert_and_a_missing_gate_is_inert() {
    ScriptedGame g;
    g.declare(0, 63);
    g.gate_verdict = 0u;  // never written by a loader; not ACTIVE
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    TK_CHECK_EQ(g.calls(), 0u);
    TK_CHECK(!c.active);

    ScriptedGame h;
    h.declare(0, 63);
    Bridge b = h.bridge();
    b.session_gate = nullptr;
    Core d;
    d.init(b, kSignedMinutes);
    new_map_to_init_post(&d);
    TK_CHECK_EQ(h.calls(), 0u);
    TK_CHECK(!d.active);
}

static void test_a_new_clearing_resets_the_verdict_and_asks_again() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    TK_CHECK(c.active);
    int32_t v = 0;
    TK_CHECK(c.lookup(31, &v));

    g.gate_verdict = CIVML_GATE_INERT;  // the next game is a network game
    g.forget_calls();
    c.on_pre_init(false);
    TK_CHECK(!c.active);
    TK_CHECK(!c.lookup(31, &v));  // the earlier band is gone, and the verdict is the new one
    c.on_post_init(false);
    TK_CHECK_EQ(g.calls(), 0u);

    ready(&c);  // the inert new map's own setupGraphical: no load
    TK_CHECK_EQ(g.gate_calls, 1u);

    g.gate_verdict = CIVML_GATE_ACTIVE;
    c.on_pre_reset();  // the teardown clears the verdict; nothing is asked until setupGraphical
    TK_CHECK(!c.active);
    TK_CHECK_EQ(g.gate_calls, 1u);
    ready(&c);  // the load
    TK_CHECK_EQ(g.gate_calls, 2u);
    TK_CHECK(c.active);
    TK_CHECK(c.lookup(31, &v));

    g.gate_verdict = CIVML_GATE_INERT;
    c.on_pre_reset();
    TK_CHECK(!c.active);
    TK_CHECK(!c.lookup(31, &v));
    g.forget_calls();
    ready(&c);  // another load: asked again, and the new verdict holds
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK_EQ(g.calls(), 0u);
    TK_CHECK(!c.active);
}

static void test_an_init_that_carries_data_asks_nothing() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    c.on_pre_init(true);
    c.on_post_init(true);
    ready(&c);
    TK_CHECK_EQ(g.gate_calls, 0u);
    TK_CHECK_EQ(g.calls(), 0u);
}

// The loader's origin decides, not the core's phase. A READY with origin NEW_MAP that closes no new map here (its INIT_BEGIN
// was not delivered: `missed`) clears the earlier map's band and reads nothing, with one WARN line, from Done and from Idle.
static void test_a_new_map_ready_whose_start_was_missed_is_whole_grid() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    ready(&c);
    int32_t v = 0;
    TK_CHECK(c.lookup(31, &v));
    g.forget_calls();
    c.on_ready(kOriginNewMap);   // from Done
    TK_CHECK(!c.lookup(31, &v));
    TK_CHECK(c.phase == kPhaseDone);
    TK_CHECK_EQ(g.calls(), 0u);
    TK_CHECK_EQ(g.gate_calls, 0u);
    TK_CHECK(g.logged("latitude-rows missed-start origin=new-map treated=whole-grid"));
    c.on_pre_reset();
    c.on_ready(kOriginNewMap);   // from Idle
    TK_CHECK(!c.lookup(31, &v));
    TK_CHECK_EQ(g.calls(), 0u);
}

// A READY with origin LOAD is a load in any state: while a new map was still open here (its READY was missed), the open
// map's rows are forgotten and the load is gated and read.
static void test_a_load_ready_is_a_load_whatever_the_phase() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    TK_CHECK(c.phase == kPhaseAwaitCheck);
    g.forget_calls();
    g.declare(10, 40);
    c.on_ready(kOriginLoad);
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK_EQ(g.info_calls, 1u);
    TK_CHECK(g.logged("latitude-rows read origin=load outcome=band rows=10..40"));
    TK_CHECK(c.phase == kPhaseDone);
    TK_CHECK(c.origin == kOriginLoad);
    c.on_ready(kOriginNone);   // not an origin the loader sends with READY: nothing
    TK_CHECK(c.phase == kPhaseDone);
    TK_CHECK_EQ(g.info_calls, 1u);
}

// A lost INIT_END (the loader classified it and could not deliver it: `missed` rose). The READY that closes the map carries
// the risen counter: the core clears to whole grid first (one WARN line), so the READY finds no open map, says so and reads
// nothing; no band of this or an earlier game is applied. The lookup path's own check (note_missed from map_state) clears
// the same way between the lost event and the READY, once.
static void test_a_lost_init_end_is_whole_grid_at_its_ready() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    ready(&c);
    int32_t v = 0;
    TK_CHECK(c.lookup(31, &v));   // game 1: a band
    g.forget_calls();
    TK_CHECK(!c.note_missed(0));  // every event of game 1 was delivered: nothing changes
    TK_CHECK(c.lookup(31, &v));
    c.on_pre_init(false);         // game 2 starts: INIT_BEGIN delivered, the gate asked
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK(c.phase == kPhaseAwaitInitPost);
    // INIT_END is not delivered (missed 0 -> 1). The lookup path asks map_state and sees the risen counter.
    TK_CHECK(c.note_missed(1));
    TK_CHECK(c.phase == kPhaseIdle);
    TK_CHECK(!c.active);
    TK_CHECK(g.logged("latitude-rows missed-event missed=1 seen=0 treated=whole-grid"));
    TK_CHECK(!c.note_missed(1));  // seen: one WARN line for the transition, not one per lookup
    TK_CHECK_EQ(g.lines_at(CIVML_LOG_WARN), 1u);
    TK_CHECK(!c.lookup(31, &v));
    // The READY that closes the map (missed=1, already seen): no new map is open here, so whole grid with the missed-start line.
    TK_CHECK(!c.note_missed(1));
    c.on_ready(kOriginNewMap);
    TK_CHECK(g.logged("latitude-rows missed-start origin=new-map treated=whole-grid"));
    TK_CHECK(!c.lookup(31, &v));
    TK_CHECK_EQ(g.calls(), 0u);   // no read for a map whose generation the core did not see
    TK_CHECK_EQ(g.gate_calls, 1u);

    // The same loss seen first by the handler: the READY carries missed=2 while the core last saw 1.
    c.on_pre_init(false);
    TK_CHECK(c.phase == kPhaseAwaitInitPost);
    g.forget_calls();
    TK_CHECK(c.note_missed(2));   // the handler's check, before it steps the core by the READY
    c.on_ready(kOriginNewMap);
    TK_CHECK(g.logged("latitude-rows missed-event missed=2 seen=1 treated=whole-grid"));
    TK_CHECK(g.logged("latitude-rows missed-start origin=new-map"));
    TK_CHECK(c.phase == kPhaseDone);
    TK_CHECK(!c.lookup(31, &v));
    TK_CHECK_EQ(g.calls(), 0u);
}

// A lost load READY (a save loaded while the loader could not deliver: `missed` rose, and nothing more is delivered until
// the next game). Without the check the band and the active verdict of the game before would carry into the loaded game,
// which may be a network or PBEM game (CEF-002 item 3). The lookup path's check clears at the first lookup that would apply
// the band; the next delivered event steps the core normally.
static void test_a_lost_load_ready_drops_the_band_of_the_game_before() {
    ScriptedGame g;
    g.declare(0, 63);
    Core c;
    c.init(g.bridge(), kSignedMinutes);
    new_map_to_init_post(&c);
    ready(&c);
    int32_t v = 0;
    TK_CHECK(c.lookup(31, &v));
    TK_CHECK_EQ(v, kMin31);
    g.forget_calls();
    // The load's READY is not delivered (missed 0 -> 1). The core still holds game 1's band and verdict ...
    TK_CHECK(c.active && c.cache.has_band);
    // ... until the lookup path's check: cleared, and every row passes through.
    TK_CHECK(c.note_missed(1));
    TK_CHECK(!c.active);
    TK_CHECK(!c.cache.has_band);
    TK_CHECK(c.phase == kPhaseIdle);
    v = 777;
    for (int32_t row = 0; row < 136; ++row) {
        TK_CHECK(!c.lookup(row, &v));
    }
    TK_CHECK_EQ(v, 777);
    TK_CHECK(g.logged("latitude-rows missed-event missed=1 seen=0 treated=whole-grid"));
    TK_CHECK_EQ(g.lines_at(CIVML_LOG_WARN), 1u);
    TK_CHECK_EQ(g.calls(), 0u);   // nothing asked: the gate and the read belong to a delivered event
    TK_CHECK_EQ(g.gate_calls, 0u);
    // The next game is delivered whole: a new map asks and reads as usual.
    TK_CHECK(!c.note_missed(1));
    new_map_to_init_post(&c);
    ready(&c);
    TK_CHECK_EQ(g.gate_calls, 1u);
    TK_CHECK(c.lookup(31, &v));
    TK_CHECK_EQ(v, kMin31);

    // The same loss seen first by the handler, at the next delivered event (a teardown carrying missed=2).
    g.forget_calls();
    TK_CHECK(c.note_missed(2));
    c.on_pre_reset();
    TK_CHECK(!c.lookup(31, &v));
    TK_CHECK(g.logged("latitude-rows missed-event missed=2 seen=1 treated=whole-grid"));
}

// A core that was never armed takes no counter and logs nothing.
static void test_an_unarmed_core_ignores_missed() {
    Core c = Core();
    TK_CHECK(!c.note_missed(5));
    TK_CHECK_EQ(c.seen_missed, 0u);
}

int main() {
    TK_RUN(test_a_fresh_core_is_whole_grid_and_asks_nothing);
    TK_RUN(test_a_core_never_armed_does_nothing);
    TK_RUN(test_a_new_map_reads_at_init_post_and_checks_at_setup_graphical);
    TK_RUN(test_the_percent_degrees_kind_serves_its_own_values);
    TK_RUN(test_the_clamp_past_the_poles_in_signed_minutes);
    TK_RUN(test_a_check_that_differs_is_logged_and_the_generation_answer_kept);
    TK_RUN(test_a_held_band_is_not_answered_while_the_core_is_inert);
    TK_RUN(test_a_check_that_agrees_but_for_the_grid_is_a_mismatch);
    TK_RUN(test_a_warm_load_after_a_teardown_reads_at_setup_graphical_only);
    TK_RUN(test_a_load_with_no_lookup_between_logs_a_zero_count);
    TK_RUN(test_a_cold_load_reads_at_the_first_setup_graphical);
    TK_RUN(test_a_cold_load_counts_lookups_before_the_read);
    TK_RUN(test_a_setup_graphical_after_a_finished_map_is_a_load);
    TK_RUN(test_an_inert_load_from_a_finished_map_forgets_the_earlier_band);
    TK_RUN(test_a_new_map_clears_the_earlier_band_before_anything_is_read);
    TK_RUN(test_start_path_new_game_reads_at_generation_and_its_setup_graphical_is_no_load);
    TK_RUN(test_start_path_regenerate_triggers_nothing_and_keeps_the_cache);
    TK_RUN(test_start_path_world_builder_keeps_the_whole_grid_and_reads_nothing);
    TK_RUN(test_start_path_network_load_is_inert_and_logs_the_inert_line);
    TK_RUN(test_start_path_teardown_then_new_game_is_a_new_map_not_a_load);
    TK_RUN(test_an_inert_new_map_consumes_its_setup_graphical);
    TK_RUN(test_a_setup_graphical_after_a_new_maps_clearing_without_init_post_reads_nothing);
    TK_RUN(test_the_whole_grid_declarations_are_silent);
    TK_RUN(test_each_invalid_or_partial_answer_is_whole_grid_with_one_line);
    TK_RUN(test_a_failed_generation_read_gets_no_check);
    TK_RUN(test_a_map_info_failure_or_nonsense_is_a_failed_read);
    TK_RUN(test_a_map_that_wraps_in_y_ignores_the_rows);
    TK_RUN(test_a_map_that_wraps_only_in_x_uses_the_rows);
    TK_RUN(test_top_and_bottom_latitude_come_from_the_map_not_from_the_rows);
    TK_RUN(test_a_second_map_replaces_the_first);
    TK_RUN(test_the_gate_is_asked_in_the_pre_call_of_init_before_any_read_once_per_map);
    TK_RUN(test_an_inert_gate_at_generation_reads_nothing_and_every_row_passes_through);
    TK_RUN(test_an_inert_gate_at_a_load_reads_nothing);
    TK_RUN(test_an_active_gate_at_a_load_reads_as_before);
    TK_RUN(test_a_gate_error_is_inert_whatever_verdict_it_wrote);
    TK_RUN(test_a_verdict_other_than_active_is_inert_and_a_missing_gate_is_inert);
    TK_RUN(test_a_new_clearing_resets_the_verdict_and_asks_again);
    TK_RUN(test_an_init_that_carries_data_asks_nothing);
    TK_RUN(test_a_new_map_ready_whose_start_was_missed_is_whole_grid);
    TK_RUN(test_a_load_ready_is_a_load_whatever_the_phase);
    TK_RUN(test_a_lost_init_end_is_whole_grid_at_its_ready);
    TK_RUN(test_a_lost_load_ready_drops_the_band_of_the_game_before);
    TK_RUN(test_an_unarmed_core_ignores_missed);
    return tk_finish();
}

// tests/automation/test_map_report.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the automation module's general load line
//          (modules/automation/core/map_report.h) against a fake port: one `map-ready` line per READY event with the event's own
//          origin and counters, in the exact format harness/load_witness.py parses; nothing for RESET, INIT_BEGIN, INIT_END or a
//          struct too short to hold the counters; the `map-watch` state line from the tick on the first call and only on a
//          change of the state, `missed` or the refusal status; and that a port without `map_state` stays silent.
// Authors: Matt Modene (@mattmodene)

#include <string.h>

#include "modules/automation/core/map_report.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef::automation;

namespace {

struct Fake {
    CivmlStatus   state_status = CIVML_OK;
    CivmlMapState state = {};
    uint32_t      state_calls = 0;
    uint32_t      log_count = 0;
    uint32_t      levels[8] = {};
    char          lines[8][176] = {};

    Fake() {
        state.struct_size = sizeof state;
        state.watch = CIVML_MAPWATCH_ON;
    }
    static CivmlStatus get(void* c, CivmlMapState* out) {
        Fake* f = static_cast<Fake*>(c);
        ++f->state_calls;
        if (out->struct_size < sizeof(CivmlMapState)) {
            return CIVML_ERR_ARGUMENT;
        }
        if (f->state_status == CIVML_OK) {
            *out = f->state;
        }
        return f->state_status;
    }
    static void log(void* c, uint32_t level, const char* text) {
        Fake* f = static_cast<Fake*>(c);
        if (f->log_count < 8) {
            strncpy(f->lines[f->log_count], text, sizeof f->lines[0] - 1);
            f->levels[f->log_count] = level;
        }
        ++f->log_count;
    }
    MapReportPort port() { return MapReportPort{this, &Fake::get, &Fake::log}; }
};

CivmlMapEvent event(uint32_t ev, uint32_t origin, uint32_t game, uint32_t new_maps, uint32_t loads, uint32_t resets, uint32_t missed) {
    CivmlMapEvent e = {};
    e.struct_size = sizeof e;
    e.event = ev;
    e.origin = origin;
    e.game = game;
    e.new_maps = new_maps;
    e.loads = loads;
    e.resets = resets;
    e.missed = missed;
    return e;
}

}  // namespace

static void test_a_load_writes_one_line_with_the_events_own_counters() {
    Fake f;
    MapReport r;
    r.attach(f.port());
    const CivmlMapEvent e = event(CIVML_MAP_EV_READY, CIVML_MAP_ORIGIN_LOAD, 7, 2, 5, 4, 1);
    r.on_event(&e);
    TK_CHECK_EQ(f.log_count, 1u);
    TK_CHECK_EQ(f.levels[0], CIVML_LOG_INFO);
    TK_CHECK(strcmp(f.lines[0], "automation: map-ready origin=load game=7 new-maps=2 loads=5 resets=4 missed=1") == 0);
    TK_CHECK_EQ(f.state_calls, 0u);   // the handler reads only the event
}

static void test_a_new_map_writes_its_line_too() {
    Fake f;
    MapReport r;
    r.attach(f.port());
    const CivmlMapEvent e = event(CIVML_MAP_EV_READY, CIVML_MAP_ORIGIN_NEW_MAP, 1, 1, 0, 0, 0);
    r.on_event(&e);
    TK_CHECK_EQ(f.log_count, 1u);
    TK_CHECK(strcmp(f.lines[0], "automation: map-ready origin=new-map game=1 new-maps=1 loads=0 resets=0 missed=0") == 0);
}

static void test_the_other_events_and_a_short_struct_write_nothing() {
    Fake f;
    MapReport r;
    r.attach(f.port());
    const uint32_t others[] = {CIVML_MAP_EV_RESET, CIVML_MAP_EV_INIT_BEGIN, CIVML_MAP_EV_INIT_END, 0u, 99u};
    for (uint32_t ev : others) {
        const CivmlMapEvent e = event(ev, CIVML_MAP_ORIGIN_NEW_MAP, 1, 1, 0, 0, 0);
        r.on_event(&e);
    }
    CivmlMapEvent shrt = event(CIVML_MAP_EV_READY, CIVML_MAP_ORIGIN_LOAD, 1, 0, 1, 0, 0);
    shrt.struct_size = sizeof shrt - 1;   // `missed` would lie outside the loader's struct
    r.on_event(&shrt);
    r.on_event(nullptr);
    TK_CHECK_EQ(f.log_count, 0u);
}

static void test_an_unknown_origin_is_written_as_unknown_not_as_a_load() {
    Fake f;
    MapReport r;
    r.attach(f.port());
    const CivmlMapEvent e = event(CIVML_MAP_EV_READY, 9, 1, 0, 0, 0, 0);
    r.on_event(&e);
    TK_CHECK(strstr(f.lines[0], "origin=unknown ") != nullptr);
}

static void test_the_state_line_is_written_once_and_again_only_on_a_change() {
    Fake f;
    MapReport r;
    r.attach(f.port());
    f.state.game = 3;
    f.state.loads = 2;
    r.tick();
    TK_CHECK_EQ(f.log_count, 1u);
    TK_CHECK_EQ(f.levels[0], CIVML_LOG_INFO);
    TK_CHECK(strcmp(f.lines[0], "automation: map-watch state=on game=3 loads=2 missed=0") == 0);
    f.state.game = 4;   // a new game alone is the map-ready line's to say, not this one's
    f.state.loads = 3;
    r.tick();
    r.tick();
    TK_CHECK_EQ(f.log_count, 1u);
    f.state.missed = 1;   // an event the loader could not deliver
    r.tick();
    TK_CHECK_EQ(f.log_count, 2u);
    TK_CHECK_EQ(f.levels[1], CIVML_LOG_INFO);   // still `on`: INFO
    TK_CHECK(strcmp(f.lines[1], "automation: map-watch state=on game=4 loads=3 missed=1") == 0);
    f.state.watch = CIVML_MAPWATCH_UNAVAILABLE;   // the loader withdrew the watch
    r.tick();
    TK_CHECK_EQ(f.log_count, 3u);
    TK_CHECK_EQ(f.levels[2], CIVML_LOG_WARN);
    TK_CHECK(strcmp(f.lines[2], "automation: map-watch state=unavailable game=4 loads=3 missed=1") == 0);
    r.tick();
    TK_CHECK_EQ(f.log_count, 3u);
}

// `pending` is expected at every normal start (ticks run before `gamedll-ready` arms the watch): INFO. A refused call is WARN.
static void test_pending_is_info_and_a_refused_state_call_is_a_warning() {
    Fake f;
    MapReport r;
    r.attach(f.port());
    f.state.watch = CIVML_MAPWATCH_PENDING;
    r.tick();
    TK_CHECK_EQ(f.levels[0], CIVML_LOG_INFO);
    TK_CHECK(strcmp(f.lines[0], "automation: map-watch state=pending game=0 loads=0 missed=0") == 0);
    f.state_status = CIVML_ERR_DISABLED;
    r.tick();
    TK_CHECK_EQ(f.log_count, 2u);
    TK_CHECK_EQ(f.levels[1], CIVML_LOG_WARN);
    TK_CHECK(strcmp(f.lines[1], "automation: map-watch state=unknown status=11") == 0);   // CIVML_ERR_DISABLED
    r.tick();
    TK_CHECK_EQ(f.log_count, 2u);
    f.state_status = CIVML_OK;
    f.state.watch = CIVML_MAPWATCH_ON;
    r.tick();
    TK_CHECK_EQ(f.log_count, 3u);
    TK_CHECK_EQ(f.levels[2], CIVML_LOG_INFO);
}

static void test_a_port_without_map_state_writes_no_state_line() {
    Fake f;
    MapReport r;
    MapReportPort p = f.port();
    p.state = nullptr;
    r.attach(p);
    r.tick();
    TK_CHECK_EQ(f.log_count, 0u);
    const CivmlMapEvent e = event(CIVML_MAP_EV_READY, CIVML_MAP_ORIGIN_LOAD, 1, 0, 1, 0, 0);
    r.on_event(&e);   // the load line needs only the log
    TK_CHECK_EQ(f.log_count, 1u);
}

static void test_the_words() {
    TK_CHECK(strcmp(map_origin_word(CIVML_MAP_ORIGIN_NONE), "none") == 0);
    TK_CHECK(strcmp(map_origin_word(CIVML_MAP_ORIGIN_NEW_MAP), "new-map") == 0);
    TK_CHECK(strcmp(map_origin_word(CIVML_MAP_ORIGIN_LOAD), "load") == 0);
    TK_CHECK(strcmp(map_watch_word(CIVML_MAPWATCH_PENDING), "pending") == 0);
    TK_CHECK(strcmp(map_watch_word(CIVML_MAPWATCH_ON), "on") == 0);
    TK_CHECK(strcmp(map_watch_word(CIVML_MAPWATCH_UNAVAILABLE), "unavailable") == 0);
    TK_CHECK(strcmp(map_watch_word(0), "unknown") == 0);
}

int main() {
    TK_RUN(test_a_load_writes_one_line_with_the_events_own_counters);
    TK_RUN(test_a_new_map_writes_its_line_too);
    TK_RUN(test_the_other_events_and_a_short_struct_write_nothing);
    TK_RUN(test_an_unknown_origin_is_written_as_unknown_not_as_a_load);
    TK_RUN(test_the_state_line_is_written_once_and_again_only_on_a_change);
    TK_RUN(test_pending_is_info_and_a_refused_state_call_is_a_warning);
    TK_RUN(test_a_port_without_map_state_writes_no_state_line);
    TK_RUN(test_the_words);
    return tk_finish();
}

// lib/latitude/core.cpp
//
// Purpose: the per-map row cache and its state machine (FIX-002 Decision item 4), stepped by the loader's map events
//          (lib/latitude/host.cpp): when the rows are cleared, when they are read through the Python bridge, the check
//          read, and the lookup the adapter's detour makes.
//          Portable: the bridge is injected, no platform header. Restricted subset.
// Authors: Matt Modene (@mattmodene)

#include "vendor/loader/lib/fixkit/text.h"
#include "lib/latitude/latitude.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace latitude {

namespace {

const char* origin_word(Origin o) {
    switch (o) {
        case kOriginNewMap:
            return "new-map";
        case kOriginLoad:
            return "load";
        case kOriginNone:
            break;
    }
    return "none";
}

// Append `key` and then `word` (`key=word` pieces of a line). Kept out of line on purpose: Text::put inlined at each
// site of the core's lines cost the adapters a 512-byte file step when the inert line was added (measured 2026-12-03).
__attribute__((noinline)) void put_pair(LogText* t, const char* key, const char* word) {
    t->put(key);
    t->put(word);
}

// `latitude-rows ` then `key` and `word`: the line's head, with the prefix stored once instead of in every key literal (a trim
// taken before the size-budget raise of 2026-12-15, tools/size-budget.txt).
__attribute__((noinline)) void put_head(LogText* t, const char* key, const char* word) {
    t->put("latitude-rows ");
    put_pair(t, key, word);
}

const char* kind_word(FormulaKind k) {
    return k == kSignedMinutes ? "signed-minutes" : "percent-degrees";
}

// A signed number for a log line (the builder's own put_u32 is unsigned).
void put_i32(LogText* t, const char* key, int32_t v) {
    t->put(key);
    if (v < 0) {
        t->put("-");
        t->put_u32(nullptr, static_cast<uint32_t>(0) - static_cast<uint32_t>(v));
    } else {
        t->put_u32(nullptr, static_cast<uint32_t>(v));
    }
}

bool same_cache(const MapCache& a, const MapCache& b) {
    return a.outcome == b.outcome && a.grid_width == b.grid_width && a.grid_height == b.grid_height &&
           a.wrap_x == b.wrap_x && a.wrap_y == b.wrap_y && a.top_latitude == b.top_latitude &&
           a.bottom_latitude == b.bottom_latitude && a.bottom_row == b.bottom_row && a.top_row == b.top_row;
}

}  // namespace

void Core::init(const Bridge& bridge_in, FormulaKind kind_in) {
    bridge = bridge_in;
    kind = kind_in;
    armed = true;
    active = false;
    phase = kPhaseIdle;  // no map known yet (a cold load is the loader's READY with origin LOAD)
    origin = kOriginNone;
    pending_lookups = 0;
    reads = 0;
    seen_missed = 0;
    cache = MapCache();
}

void Core::log(uint32_t level, const char* text) const {
    if (bridge.log != nullptr) {
        bridge.log(bridge.ctx, level, text);
    }
}

void Core::clear(Origin new_origin, Phase new_phase) {
    cache = MapCache();  // whole grid; any earlier read is forgotten
    active = false;      // the verdict is the gate's, asked again for each game
    origin = new_origin;
    phase = new_phase;
    pending_lookups = 0;
}

void Core::on_pre_init(bool has_init_data) {
    if (!armed) {
        return;
    }
    // A new map is an init with no init data (observed, FIX-002 Context). An init that carries data is a start path
    // decided here without a read (a World Builder file, a scenario): whole grid, and its READY reads nothing.
    if (has_init_data) {
        clear(kOriginNone, kPhaseAwaitSetup);
    } else {
        clear(kOriginNewMap, kPhaseAwaitInitPost);
        if (!ask_gate()) {
            phase = kPhaseAwaitSetup;  // inert: no read for this game, the detour passes through
        }
    }
}

// Ask the loader's session gate once for the game that is starting; stores the verdict. False (inert) on any
// status but OK, on a verdict but ACTIVE and when the bridge has no gate (the safe reading). Every inert decision
// logs one INFO line, so a network or PBEM start is visible whether or not the loader's verdict line changed.
bool Core::ask_gate() {
    uint32_t verdict = CIVML_GATE_INERT;
    CivmlStatus s = CIVML_ERR_ARGUMENT;
    if (bridge.session_gate != nullptr) {
        s = bridge.session_gate(bridge.ctx, &verdict);
    }
    active = (s == CIVML_OK && verdict == CIVML_GATE_ACTIVE);
    if (s != CIVML_OK) {
        LogText t;
        put_head(&t, "gate-failed origin=", origin_word(origin));
        t.put_u32(" status=", static_cast<uint32_t>(s));
        t.put(" treated=inert");
        log(CIVML_LOG_WARN, t.c_str());
    }
    if (!active) {
        LogText t;
        put_head(&t, "inert origin=", origin_word(origin));
        t.put_u32(" pending-lookups=", pending_lookups);
        log(CIVML_LOG_INFO, t.c_str());
        pending_lookups = 0;
    }
    return active;
}

void Core::on_pre_reset() {
    if (!armed) {
        return;
    }
    // The exe resets the map only to tear down the game in force (quit to the menu, or leaving it to load another
    // save), with or without init data. A save's own reset runs inside the game DLL's map read and the loader never
    // sees it. After the teardown no map is known, as at process start.
    clear(kOriginNone, kPhaseIdle);
}

void Core::on_post_init(bool has_init_data) {
    if (!armed || has_init_data || phase != kPhaseAwaitInitPost) {
        return;
    }
    MapCache fresh = MapCache();
    if (pull(&fresh, false)) {
        cache = fresh;
        phase = kPhaseAwaitCheck;  // its READY re-reads and compares
    } else {
        phase = kPhaseAwaitSetup;  // whole grid for this map; no check of a read that failed at its READY
    }
}

void Core::on_ready(Origin ready_origin) {
    if (!armed) {
        return;
    }
    if (ready_origin == kOriginNewMap) {
        switch (phase) {
            case kPhaseAwaitCheck: {  // closes a new map whose generation read succeeded: the check
                MapCache again = MapCache();
                const bool ok = pull(&again, true);
                phase = kPhaseDone;
                if (ok && !same_cache(again, cache)) {  // a failed quiet read logged its own line; the generation's answer stands
                    LogText t;
                    t.put("latitude-rows check-mismatch kept=generation");
                    put_i32(&t, " gen-rows=", cache.bottom_row);
                    put_i32(&t, "..", cache.top_row);
                    put_i32(&t, " now-rows=", again.bottom_row);
                    put_i32(&t, "..", again.top_row);
                    put_pair(&t, " gen-outcome=", outcome_word(cache.outcome));
                    put_pair(&t, " now-outcome=", outcome_word(again.outcome));
                    log(CIVML_LOG_WARN, t.c_str());
                }
                return;
            }
            case kPhaseAwaitInitPost:  // closes a new map decided without a read: nothing more
            case kPhaseAwaitSetup:
                phase = kPhaseDone;
                return;
            case kPhaseIdle:
            case kPhaseDone:
                break;
        }
        // The loader closed a new map whose start this core never saw (its INIT_BEGIN was not delivered, `missed`): no
        // verdict was asked and no rows were read for it, so whatever is held belongs to another map. Whole grid until the
        // next game start.
        clear(kOriginNewMap, kPhaseDone);
        log(CIVML_LOG_WARN, "latitude-rows missed-start origin=new-map treated=whole-grid");
        return;
    }
    if (ready_origin != kOriginLoad) {
        return;  // the loader sends no other origin with READY
    }
    // A load: the map in place was read from a save by the game DLL (its own reset and read, unseen by the loader). From
    // any state but Idle the earlier map's rows are forgotten first; from Idle the lookups counted since the teardown are
    // kept for the log.
    if (phase != kPhaseIdle) {
        clear(kOriginLoad, kPhaseIdle);
    } else {
        origin = kOriginLoad;
    }
    if (ask_gate()) {
        MapCache fresh = MapCache();
        if (pull(&fresh, false)) {
            cache = fresh;
        }
    }
    phase = kPhaseDone;
}

bool Core::note_missed(uint32_t missed) {
    if (!armed || missed == seen_missed) {
        return false;
    }
    // An event was classified and not delivered since the last one seen (a lost INIT_BEGIN, INIT_END, RESET or load
    // READY): what is held may belong to another game, and so may the verdict. Whole grid, no map known, until the next
    // delivered event steps the core again.
    LogText t;
    t.put_u32("latitude-rows missed-event missed=", missed);
    t.put_u32(" seen=", seen_missed);
    t.put(" treated=whole-grid");
    seen_missed = missed;
    clear(kOriginNone, kPhaseIdle);
    log(CIVML_LOG_WARN, t.c_str());
    return true;
}

bool Core::lookup(int32_t plot_row, int32_t* out) {
    if (!armed) {
        return false;
    }
    if (phase == kPhaseAwaitInitPost || phase == kPhaseIdle) {
        if (pending_lookups != 0xFFFFFFFFu) {
            ++pending_lookups;  // a latitude read made while the rows are due (FIX-002 obligation "ordering at run time")
        }
    }
    if (!active || !cache.has_band || cache.wrap_y != 0) {  // inert (the session gate's verdict) passes through whatever the cache holds
        return false;
    }
    const int32_t pos = band_position(plot_row, cache.bottom_row, cache.top_row);
    const int32_t rows = cache.top_row - cache.bottom_row + 1;
    if (kind == kSignedMinutes) {
        *out = signed_minutes(pos, rows, cache.bottom_latitude, cache.top_latitude);
        return true;
    }
    if (kind == kPercentDegrees) {
        *out = percent_degrees(pos, rows, cache.bottom_latitude, cache.top_latitude);
        return true;
    }
    return false;
}

bool Core::pull(MapCache* out, bool quiet) {
    ++reads;
    const char* when = origin_word(origin);

    CivmlMapInfo info = CivmlMapInfo();
    info.struct_size = sizeof(CivmlMapInfo);
    if (bridge.map_info == nullptr || bridge.mapscript_call == nullptr) {
        LogText t;
        put_head(&t, "read-failed origin=", when);
        t.put(" step=bridge reason=absent");
        log(CIVML_LOG_WARN, t.c_str());
        return false;
    }
    const CivmlStatus mi = bridge.map_info(bridge.ctx, &info);
    if (mi != CIVML_OK) {
        LogText t;
        put_head(&t, quiet ? "check-read-failed origin=" : "read-failed origin=", when);
        t.put_u32(" step=map-info status=", mi);
        log(CIVML_LOG_WARN, t.c_str());
        return false;
    }
    if (info.grid_height < 1 || info.grid_height > kMaxGridHeight || info.grid_width < 1 ||
        info.top_latitude > kMaxLatitude || info.top_latitude < -kMaxLatitude || info.bottom_latitude > kMaxLatitude ||
        info.bottom_latitude < -kMaxLatitude) {
        LogText t;
        put_head(&t, "read-failed origin=", when);
        t.put(" step=map-info reason=out-of-range");
        put_i32(&t, " height=", info.grid_height);
        put_i32(&t, " top=", info.top_latitude);
        put_i32(&t, " bottom=", info.bottom_latitude);
        log(CIVML_LOG_WARN, t.c_str());
        return false;
    }

    MapCache c = MapCache();
    c.grid_width = info.grid_width;
    c.grid_height = info.grid_height;
    c.wrap_x = info.wrap_x != 0 ? 1 : 0;
    c.wrap_y = info.wrap_y != 0 ? 1 : 0;
    c.top_latitude = info.top_latitude;
    c.bottom_latitude = info.bottom_latitude;
    c.outcome = kWholeWrapped;
    c.bottom_row = -1;
    c.top_row = -1;

    if (c.wrap_y == 0) {  // a map that wraps in Y ignores the rows: they are not asked
        RowReading bottom = RowReading();
        RowReading top = RowReading();
        bottom.status = bridge.mapscript_call(bridge.ctx, "getLatitudeBottomRow", &bottom.value);
        top.status = bridge.mapscript_call(bridge.ctx, "getLatitudeTopRow", &top.value);
        const Rows r = evaluate_rows(bottom, top, c.grid_height);
        c.outcome = r.outcome;
        c.bottom_row = r.bottom;
        c.top_row = r.top;
        c.has_band = r.outcome == kBand;
        if (bottom.status != CIVML_OK && bottom.status != CIVML_ERR_NOT_FOUND) {
            c.bottom_row = -1;
        }
        if (top.status != CIVML_OK && top.status != CIVML_ERR_NOT_FOUND) {
            c.top_row = -1;
        }
    }

    const bool failed = c.outcome == kWholeFailed;
    // The generation and load reads log one line each; the check read logs only a difference (and a failure above).
    if (!quiet || failed) {
        LogText t;
        put_head(&t, quiet ? "check-read-failed origin=" : "read origin=", when);
        put_pair(&t, " outcome=", outcome_word(c.outcome));
        put_i32(&t, " rows=", c.bottom_row);
        put_i32(&t, "..", c.top_row);
        t.put_u32(" grid=", static_cast<uint32_t>(c.grid_width));
        t.put_u32("x", static_cast<uint32_t>(c.grid_height));
        t.put_u32(" wrap=", static_cast<uint32_t>(c.wrap_x));
        t.put_u32(nullptr, static_cast<uint32_t>(c.wrap_y));
        put_i32(&t, " lat=", c.bottom_latitude);
        put_i32(&t, "..", c.top_latitude);
        put_pair(&t, " kind=", kind_word(kind));
        if (!quiet) {
            t.put_u32(" pending-lookups=", pending_lookups);
        }
        uint32_t level = CIVML_LOG_INFO;
        if (c.outcome == kWholePartial || c.outcome == kWholeInvalid || failed) {
            level = CIVML_LOG_WARN;
        } else if (c.outcome == kWholeNoFunctions || c.outcome == kWholeDeclared || c.outcome == kWholeWrapped) {
            level = CIVML_LOG_DEBUG;
        }
        log(level, t.c_str());
    }
    if (!quiet) {
        pending_lookups = 0;
    }
    *out = c;
    return !failed;
}

}  // namespace latitude
}  // namespace civ4cef

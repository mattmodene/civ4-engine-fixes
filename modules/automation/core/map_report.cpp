// modules/automation/core/map_report.cpp
//
// Purpose: the general load line and the map-watch state line (modules/automation/core/map_report.h). Restricted subset.
// Authors: Matt Modene (@mattmodene)

#include "modules/automation/core/map_report.h"

#include <stddef.h>

#include "vendor/loader/lib/fixkit/text.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace automation {

const char* map_origin_word(uint32_t origin) {
    switch (origin) {
        case CIVML_MAP_ORIGIN_NONE: return "none";
        case CIVML_MAP_ORIGIN_NEW_MAP: return "new-map";
        case CIVML_MAP_ORIGIN_LOAD: return "load";
        default: return "unknown";
    }
}

const char* map_watch_word(uint32_t watch) {
    switch (watch) {
        case CIVML_MAPWATCH_PENDING: return "pending";
        case CIVML_MAPWATCH_ON: return "on";
        case CIVML_MAPWATCH_UNAVAILABLE: return "unavailable";
        default: return "unknown";
    }
}

void MapReport::log_line(uint32_t level, const char* text) {
    if (port_.log != nullptr) {
        port_.log(port_.ctx, level, text);
    }
}

void MapReport::on_event(const CivmlMapEvent* event) {
    // Every field this line names lies inside the loader's struct, or the event is not read at all.
    if (event == nullptr || event->struct_size < offsetof(CivmlMapEvent, missed) + sizeof event->missed ||
        event->event != CIVML_MAP_EV_READY) {
        return;
    }
    LogText line;
    line.put("automation: map-ready origin=");
    line.put(map_origin_word(event->origin));
    line.put_u32(" game=", event->game);
    line.put_u32(" new-maps=", event->new_maps);
    line.put_u32(" loads=", event->loads);
    line.put_u32(" resets=", event->resets);
    line.put_u32(" missed=", event->missed);
    log_line(CIVML_LOG_INFO, line.buf);
}

void MapReport::tick() {
    if (port_.state == nullptr) {
        return;
    }
    CivmlMapState s = CivmlMapState();
    s.struct_size = sizeof s;
    const CivmlStatus st = port_.state(port_.ctx, &s);
    const uint32_t watch = st == CIVML_OK ? s.watch : 0u;
    const uint32_t missed = st == CIVML_OK ? s.missed : 0u;
    if (logged_ && watch == last_watch_ && missed == last_missed_ && st == last_status_) {
        return;
    }
    logged_ = true;
    last_watch_ = watch;
    last_missed_ = missed;
    last_status_ = st;
    LogText line;
    line.put("automation: map-watch state=");
    line.put(st == CIVML_OK ? map_watch_word(watch) : "unknown");
    if (st == CIVML_OK) {
        line.put_u32(" game=", s.game);
        line.put_u32(" loads=", s.loads);
        line.put_u32(" missed=", missed);
    } else {
        line.put_u32(" status=", st);
    }
    // `pending` is INFO: every normal start ticks before `gamedll-ready` arms the watch. `unavailable` and `unknown` are WARN.
    const bool expected = st == CIVML_OK && (watch == CIVML_MAPWATCH_ON || watch == CIVML_MAPWATCH_PENDING);
    log_line(expected ? CIVML_LOG_INFO : CIVML_LOG_WARN, line.buf);
}

}  // namespace automation
}  // namespace civ4cef

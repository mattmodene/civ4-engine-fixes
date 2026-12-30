// modules/automation/core/map_report.h
//
// Purpose: the agent-automation module's general load line (AUT-002 Decision 5): it watches the loader's map watch (ABI 1.3;
//          `map_watch` and `map_state`, HOST-003 item 9 and SDK-001 11.8 in civ4-mod-loader) and writes one line to the loader
//          log for every map the loader closes (READY), whatever mod and whatever fix modules are loaded, so the harness can
//          tell a load from no load without a latitude adapter, including a same-turn reload of the same map. It also writes
//          the watch's state from the tick, so the harness can tell "no load" from "cannot see a load".
//          Receiving a map event is not a call into the game (CEF-005 item 10): the loader calls this module from inside the
//          exe's own call; the module reads the event and the loader's in-memory counters and logs, and calls nothing in the
//          game, the game DLL or Python. Portable: the loader's HostApi is reached only through the port below, so it is tested
//          natively with a fake. Restricted subset; no allocation, no library call.
// Authors: Matt Modene (@mattmodene)
//
// THE LINES (written through the loader's log, so each reads `... module=automation automation: <text>`; harness/load_witness.py is
// the one parser of them, and they change only together with it):
//
//   automation: map-ready origin=<new-map|load> game=<n> new-maps=<n> loads=<n> resets=<n> missed=<n>
//       INFO, once per READY event the loader delivers, from the map handler (context C, the game thread, inside the exe's
//       call to CvMap::setupGraphical). The numbers are the event's own: `game` the loader's game number, `new-maps`,
//       `loads` and `resets` its counts for the process, `missed` the events it classified and could not deliver so far.
//       `loads` rises by exactly one per load the loader delivered; a load it did not deliver raises `missed` instead.
//       RESET, INIT_BEGIN and INIT_END write nothing (the loader's own `phase=map-event` line records every event).
//
//   automation: map-watch state=<on|pending|unavailable|unknown> game=<n> loads=<n> missed=<n>
//       INFO for `on` and `pending` (every normal start has ticks before `gamedll-ready` arms the watch), WARN for
//       `unavailable` and `unknown`, from the tick (the Python thread), on the first tick and then only when the state or
//       `missed` changed since the last such line. `unknown` is a refused `map_state` call: the line is then
//       `automation: map-watch state=unknown status=<n>`, with no counters. `pending`: the loader has not armed the watch (no mod DLL, or before `gamedll-ready`);
//       `unavailable`: it could not arm it or withdrew it (its own WARN line says why). With no `on` line the module sees no
//       game start, and a reader must not take silence for "nothing loaded".
//
// The module registers its handler in `module_init` (a refused registration is one WARN line, `automation: map-watch off
// reason=register-refused status=<n>`, and the rest of the module runs on).

#ifndef CIV4CEF_AUTOMATION_CORE_MAP_REPORT_H
#define CIV4CEF_AUTOMATION_CORE_MAP_REPORT_H

#include <stdint.h>

#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace automation {

// What the report needs from the loader. `ctx` is handed back to every function.
struct MapReportPort {
    void* ctx;
    CivmlStatus (*state)(void* ctx, CivmlMapState* out);   // HostApi map_state
    void (*log)(void* ctx, uint32_t level, const char* text);
};

// The log words of the loader's constants (unknown values read `unknown`).
const char* map_origin_word(uint32_t origin);
const char* map_watch_word(uint32_t watch);

class MapReport {
public:
    constexpr MapReport() : port_{nullptr, nullptr, nullptr}, logged_(false), last_watch_(0), last_missed_(0), last_status_(0) {}

    void attach(const MapReportPort& port) {
        port_ = port;
        logged_ = false;
        last_watch_ = 0;
        last_missed_ = 0;
        last_status_ = 0;
    }

    // The map handler's body: one `map-ready` line for a READY, nothing for any other event (or a struct too short to hold the
    // counters).
    void on_event(const CivmlMapEvent* event);

    // From the tick: read `map_state`, and write the `map-watch` line on the first call and whenever the state, `missed` or the
    // refusal status changed.
    void tick();

private:
    void log_line(uint32_t level, const char* text);

    MapReportPort port_;
    bool          logged_;
    uint32_t      last_watch_;
    uint32_t      last_missed_;
    CivmlStatus   last_status_;
};

}  // namespace automation
}  // namespace civ4cef

#endif  // CIV4CEF_AUTOMATION_CORE_MAP_REPORT_H

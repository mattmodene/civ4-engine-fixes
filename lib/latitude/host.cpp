// lib/latitude/host.cpp
//
// Purpose: the loader-facing half of the latitude core: the Bridge over the HostApi's Python bridge and the session
//          gate, the handler of the loader's map watch that steps the state machine (FIX-002 item 4; ABI 1.3, HOST-003
//          item 9 in civ4-mod-loader), the capability announcement (item 5), made only while the watch is ON, and the
//          process-wide core the adapter's detour asks, with the watch check of a lookup that would apply a band (the
//          loader's map_state: a withdrawn watch marks the core dead, a risen `missed` clears it). Restricted subset. The library holds no exe slot: the loader
//          interposes the exe's calls into CvMap::reset, CvMap::init and CvMap::setupGraphical itself and tells every
//          watcher what they were.
// Authors: Matt Modene (@mattmodene)

#include "vendor/loader/lib/fixkit/text.h"
#include "lib/latitude/latitude.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace latitude {

const char* const kCapabilityId = "latitude-rows/1";

namespace {

struct HostCtx {
    CivmlModule*        self;
    const CivmlHostApi* api;
};

HostCtx g_host;
Core    g_core;

// 1 while the core is installed, 0 before install, after shutdown and once `announce` found the watch not ON. Every
// entry that reaches g_core (the map handler and the detour's lookup) checks it first, so a call that is still in
// flight, or a detour the loader could not revert (a stuck revert keeps its detour; core/modhost.cpp settle_disables
// calls module_shutdown whether or not the revert finished), never reads a core that shutdown is tearing down. Shutdown
// only clears this flag: it does not zero g_core, so there is no write for a late reader to race with. install()
// re-initialises g_core before it sets the flag again.
uint32_t g_live;

bool live() {
    return __atomic_load_n(&g_live, __ATOMIC_ACQUIRE) != 0;
}
void set_live(uint32_t v) {
    __atomic_store_n(&g_live, v, __ATOMIC_RELEASE);
}
const Core g_dead_core = {};   // what process_core() reports while the core is not live (all zero: unarmed, whole grid)

CivmlStatus CIVML_CDECL host_map_info(void* ctx, CivmlMapInfo* out) {
    const HostCtx* h = static_cast<const HostCtx*>(ctx);
    return h->api->map_info(h->self, out);
}

CivmlStatus CIVML_CDECL host_call(void* ctx, const char* function, int32_t* result) {
    const HostCtx* h = static_cast<const HostCtx*>(ctx);
    return h->api->mapscript_call(h->self, function, result);
}

CivmlStatus CIVML_CDECL host_session_gate(void* ctx, uint32_t* verdict) {
    const HostCtx* h = static_cast<const HostCtx*>(ctx);
    return h->api->session_gate(h->self, verdict, nullptr);
}

void CIVML_CDECL host_log(void* ctx, uint32_t level, const char* text) {
    const HostCtx* h = static_cast<const HostCtx*>(ctx);
    h->api->log(h->self, level, text);
}

const char* watch_word(uint32_t watch) {
    switch (watch) {
        case CIVML_MAPWATCH_PENDING:
            return "pending";
        case CIVML_MAPWATCH_ON:
            return "on";
        case CIVML_MAPWATCH_UNAVAILABLE:
            return "unavailable";
        default:
            break;
    }
    return "unknown";
}

// The one WARN line of a watch that is not ON (or a refused map_state call), at the announcement (`what` is
// " capability=withheld") and in the lookup path after it (" after=announce"). One builder for both lines: kept out of
// line so the adapters carry one copy (size budget, tools/size-budget.txt, 2026-12-15).
__attribute__((noinline)) void log_watch_off(CivmlModule* self, const CivmlHostApi* api, CivmlStatus st, uint32_t watch,
                                             const char* what) {
    LogText t;
    t.put("latitude-rows map-watch=");
    t.put(st == CIVML_OK ? watch_word(watch) : "unknown");
    if (st != CIVML_OK) {
        t.put_u32(" status=", st);
    }
    t.put(what);
    t.put(" treated=pass-through");
    api->log(self, CIVML_LOG_WARN, t.c_str());
}

}  // namespace

// The loader's map events, delivered synchronously on the game thread inside the exe's call (context C). The fields read
// are the first four of CivmlMapEvent and `missed`; a struct too short for the first four is ignored, and one too short
// for `missed` steps the core without the missed check.
void CIVML_CDECL on_map_event(CivmlModule*, const CivmlMapEvent* event) {
    if (!live() || event == nullptr || event->struct_size < offsetof(CivmlMapEvent, flags) + sizeof event->flags) {
        return;
    }
    if (event->struct_size >= offsetof(CivmlMapEvent, missed) + sizeof event->missed) {
        g_core.note_missed(event->missed);   // an event lost since the last one seen: whole grid first, then this event
    }
    const bool init_data = (event->flags & CIVML_MAP_F_INIT_DATA) != 0;
    switch (event->event) {
        case CIVML_MAP_EV_RESET:
            g_core.on_pre_reset();  // a teardown, whatever init data it carried; no read (the map is empty when reset returns)
            return;
        case CIVML_MAP_EV_INIT_BEGIN:
            g_core.on_pre_init(init_data);
            return;
        case CIVML_MAP_EV_INIT_END:
            g_core.on_post_init(init_data);
            return;
        case CIVML_MAP_EV_READY:
            if (event->origin == CIVML_MAP_ORIGIN_NEW_MAP) {
                g_core.on_ready(kOriginNewMap);
            } else if (event->origin == CIVML_MAP_ORIGIN_LOAD) {
                g_core.on_ready(kOriginLoad);
            }
            return;
        default:
            return;  // an event appended in a later ABI minor: not ours to read
    }
}

bool bridge_available(const CivmlHostApi* api) {
    if (api == nullptr) {
        return false;
    }
    return CIVML_HAS_FIELD(CivmlHostApi, api, log) && api->log != nullptr &&
           CIVML_HAS_FIELD(CivmlHostApi, api, capability_set) && api->capability_set != nullptr &&
           CIVML_HAS_FIELD(CivmlHostApi, api, capability_withdraw) && api->capability_withdraw != nullptr &&
           CIVML_HAS_FIELD(CivmlHostApi, api, mapscript_call) && api->mapscript_call != nullptr &&
           CIVML_HAS_FIELD(CivmlHostApi, api, map_info) && api->map_info != nullptr &&
           CIVML_HAS_FIELD(CivmlHostApi, api, session_gate) && api->session_gate != nullptr &&
           CIVML_HAS_FIELD(CivmlHostApi, api, map_watch) && api->map_watch != nullptr &&
           CIVML_HAS_FIELD(CivmlHostApi, api, map_state) && api->map_state != nullptr;
}

CivmlStatus install(CivmlModule* self, const CivmlHostApi* api, FormulaKind kind, const char** failed) {
    const char* dummy = nullptr;
    const char** where = failed != nullptr ? failed : &dummy;
    *where = nullptr;
    if (!bridge_available(api) || (kind != kSignedMinutes && kind != kPercentDegrees)) {
        *where = "bridge";
        return CIVML_ERR_ARGUMENT;
    }

    g_host.self = self;
    g_host.api = api;
    Bridge b;
    b.ctx = &g_host;
    b.map_info = host_map_info;
    b.mapscript_call = host_call;
    b.session_gate = host_session_gate;
    b.log = host_log;
    set_live(0);
    g_core.init(b, kind);
    set_live(1);

    const CivmlStatus s = api->map_watch(self, &on_map_event, 0);
    if (s != CIVML_OK) {
        *where = "map_watch";
        set_live(0);  // an uninstalled core passes everything through
        return s;
    }
    return CIVML_OK;
}

CivmlStatus announce(CivmlModule* self, const CivmlHostApi* api, const char** failed) {
    const char* dummy = nullptr;
    const char** where = failed != nullptr ? failed : &dummy;
    *where = nullptr;
    if (!live() || !bridge_available(api)) {
        *where = "capability";
        return CIVML_ERR_ARGUMENT;
    }
    // The capability says the band applies; it does only while the loader's watch tells this core every game start.
    CivmlMapState state = CivmlMapState();
    state.struct_size = sizeof state;
    const CivmlStatus st = api->map_state(self, &state);
    if (st != CIVML_OK || state.watch != CIVML_MAPWATCH_ON) {
        set_live(0);  // inert: every lookup passes through, stock latitudes
        log_watch_off(self, api, st, state.watch, " capability=withheld");
        return CIVML_OK;
    }
    g_core.seen_missed = state.missed;   // events missed before this point concern no game this core has seen
    const CivmlStatus cap = api->capability_set(self, kCapabilityId, 0, 0);
    if (cap != CIVML_OK) {
        *where = "capability";
        set_live(0);
        return cap;
    }
    return CIVML_OK;
}

namespace {

// The watch check of a lookup that would apply a band (latitude.h, THE WATCH CHECK IN THE LOOKUP PATH): true when the
// band may be applied. Asks map_state once; on the game thread, like the map events, so the core is never stepped by two
// callers at once.
bool watch_holds() {
    CivmlMapState state = CivmlMapState();
    state.struct_size = sizeof state;
    const CivmlStatus st = g_host.api->map_state(g_host.self, &state);
    if (st != CIVML_OK || state.watch != CIVML_MAPWATCH_ON) {
        // Withdrawn after the capability was announced (or the call refused): this core is no longer told every game
        // start, so nothing it holds may be applied again. Dead for good: the loader never re-arms a withdrawn watch.
        set_live(0);
        log_watch_off(g_host.self, g_host.api, st, state.watch, " after=announce");
        return false;
    }
    return !g_core.note_missed(state.missed);   // a lost event since the last one seen: cleared, pass through
}

}  // namespace

bool lookup(int32_t plot_row, int32_t* out) {
    if (!live()) {
        return false;
    }
    int32_t v = 0;
    if (!g_core.lookup(plot_row, &v) || !watch_holds()) {
        return false;   // a lookup that passes through anyway asks the loader nothing
    }
    *out = v;
    return true;
}

void shutdown(CivmlModule* self, const CivmlHostApi* api) {
    // The core is marked dead first, with a release store, and is not zeroed (see g_live): from here every entry passes
    // through. A capability is dropped as the module stops (the loader reverts the detour itself and stops delivering map
    // events before it calls module_shutdown: core/modhost.cpp settle_disables, plan_revert then the Shutdown entry).
    set_live(0);
    if (api != nullptr && CIVML_HAS_FIELD(CivmlHostApi, api, capability_withdraw) && api->capability_withdraw != nullptr) {
        api->capability_withdraw(self, kCapabilityId);
    }
}

const Core& process_core() {
    return live() ? g_core : g_dead_core;
}

}  // namespace latitude
}  // namespace civ4cef

// lib/latitude/latitude.h
//
// Purpose: the mod-agnostic core of the latitude fix (FIX-002 Decision items 1, 2 and 4 to 9). It names no mod. It
//          holds the row validation, the band mapping for the two formula kinds, the per-map row cache with its
//          state machine, the read through the loader's Python bridge, the handler of the loader's map watch that says
//          when to read (ABI 1.3; HOST-003 item 9 and SDK-001 11.8 in civ4-mod-loader), and the capability announcement.
//          An adapter (`adapters/<mod>/latitude/`) supplies only per-DLL data and the one detour; it links this library
//          unchanged. Restricted subset (no exceptions, RTTI, heap, library call or global constructor). The game thread
//          is the only caller of anything here after init: the loader's map events, the detoured latitude function and
//          the Python bridge all run on it.
// Authors: Matt Modene (@mattmodene)
//
// ---------------------------------------------------------------------------------------------------------------
// THE INTERFACE AN ADAPTER USES
// ---------------------------------------------------------------------------------------------------------------
//   module_init(self, api):
//     1. Identity, symbols and windows are the adapter's own (CEF-003). On any mismatch: fixkit self_disable.
//     2. if (!latitude::bridge_available(api)) self_disable(.., "python-bridge-absent", ..)       [FIX-002 item 9]
//     3. Place the ONE latitude detour with api->detour. Its replacement is the adapter's (the DLL's calling
//        convention and how it reads the plot's row are per DLL). Inside it:
//            int32_t y = <the plot's row>;
//            int32_t v;
//            if (!latitude::lookup(y, &v)) return <call the original>(...);   // pass-through
//            return v;                    // in the DLL's own units: signed minutes, or absolute percent degrees
//     4. latitude::install(self, api, kind, &failed) : arms the state machine and registers its handler with the
//        loader's map watch (`map_watch`, ABI 1.3). A non-OK status means the registration was refused: self_disable
//        with reason "map-watch-refused" and the status as detail; nothing is announced. Call it last in
//        module_init, after the detour is placed. The library holds no exe slot of its own: the loader watches the
//        exe's calls into CvMap::reset, CvMap::init and CvMap::setupGraphical and classifies them once for every
//        module (HOST-003 item 9), so another module (the automation module) can watch the same calls.
//   module_on_phase(self, info), at `gamedll-ready`: latitude::announce(self, api, &failed). The loader delivers that
//        phase only to a module whose plan was committed (a refused scan site never sees it), and it arms the watch just
//        before it. `announce` asks `map_state`: only when the watch is ON does it announce `latitude-rows/1`; otherwise
//        (PENDING, UNAVAILABLE, or a refused call) it logs one WARN line `latitude-rows map-watch=<word> capability=withheld
//        treated=pass-through`, marks the core dead (every lookup passes through: stock latitudes) and returns CIVML_OK:
//        the module stays loaded and inert, it is not disabled. A non-OK status means the capability was refused:
//        self_disable with reason "capability-refused".
//   module_shutdown(self): latitude::shutdown(self, api) withdraws the capability (the loader also withdraws it at
//        the disable, before it reverts the module's plans; withdrawing again is harmless).
//   The descriptor: target CIVML_TARGET_MOD_DLL, effect GAMESTATE, state DERIVED (CEF-002), needs at least
//        CIVML_NEEDS_GAMEDLL_READY | CIVML_NEEDS_SESSION_GATE (and CIVML_NEEDS_PDB_MAP for a PDB-symbol site),
//        abi_required: the lowest ABI that has what the adapter and this library use, 1.3 for the map watch and higher
//        when the adapter uses a later function (a PDB-located one: lib/pdbgate); spelled out, not CIVML_ABI_VERSION.
//   Nothing here calls Python except inside a map event the loader delivers (FIX-002 item 4: never from the detour,
//   never at python-ready).
//
// FORMULA KINDS (what the adapter's detour returns; `kind` is passed to install)
//   kSignedMinutes (C2C): signed whole minutes. With p = clamp(row, b, t) - b and n = t - b + 1 (rows of the band):
//        minutes = p * (top_lat - bottom_lat) * 60 / (n - 1) + 60 * bottom_lat          (one truncating division)
//   kPercentDegrees (stock BTS): whole degrees, absolute value only (docs/latitude-stock-bts.md):
//        pct = p * 100 / n;  deg = abs(bottom_lat + pct * (top_lat - bottom_lat) / 100)  (two truncating divisions)
//   Both are the DLL's own formula with the whole grid replaced by the band: row -> p, height -> n. Rows outside the
//   band take the value of the nearest band end row (the clamp). Divisions truncate toward zero.
//
// PASS-THROUGH (lookup returns false, the adapter calls the original, results are exactly stock):
//   no band in the cache ("whole grid": before any read, a failed read, no functions, -1/-1, a partial or invalid
//   pair), a map that wraps in Y (toroidal or tilted axis), or a core that was never installed.
//
// TRIGGERS (FIX-002 item 4): the loader's map events (CivmlMapEvent), delivered on the game thread, synchronously
// inside the exe's call, as a loader callback in context C. The loader classifies the calls once (core/mapwatch.h in
// civ4-mod-loader); the core takes its `origin` and no longer infers a load from its own phase.
//   RESET (before an exe CvMap::reset,      a teardown of the game in force: the cache is cleared to "whole grid" and the
//     with or without init data)            core knows no map (Idle), as at process start. A save's own reset runs inside
//                                           the game DLL's map read, which the exe reaches through the map's virtual
//                                           table: the loader never sees it, so no load depends on an exe reset.
//   INIT_BEGIN without CIVML_MAP_F_INIT_DATA  a new map: clear, then ask the loader's session gate; inert, or an error,
//                                           leaves "whole grid" for the whole game: no read, the detour passes through
//   INIT_BEGIN with CIVML_MAP_F_INIT_DATA   a start decided there (World Builder file, scenario): whole grid, and its
//                                           READY reads nothing
//   INIT_END without init data (new map)    read the rows
//   READY, origin NEW_MAP
//        - when it closes a new map whose generation read      read again and compare; a different answer is logged
//          succeeded                                           and the generation's answer is kept
//        - when it closes another new map (init with data, an  nothing
//          inert new map, a failed generation read)
//        - when no new map is open here (its INIT_BEGIN was    clear to whole grid for this map and log one WARN line
//          not delivered: `missed`)                            `latitude-rows missed-start origin=new-map treated=whole-grid`
//   READY, origin LOAD                      a load: from any state but Idle the earlier map's rows are cleared first (from
//                                           Idle the lookups counted since the teardown are kept for the log); ask the
//                                           session gate, then read the rows (inert: none)
//   The gate is asked at INIT_BEGIN of a new map and at a load's READY only, never from the detour, RESET, INIT_END or
//   the check read: one verdict per game. A read takes the stored verdict. Every inert decision logs one INFO line,
//   `latitude-rows inert origin=<new-map|load> pending-lookups=<n>`.
//   a read never runs at RESET (the map is empty then; there is no event after reset returns).
//   A read takes map_info (grid, wrap flags, top and bottom latitude) and mapscript_call of getLatitudeBottomRow and
//   getLatitudeTopRow. A refused or failed call leaves "whole grid" for that map and logs one line.
//   The count of latitude lookups made while a read was pending (after a new map's clearing, or while Idle, which
//   covers the game DLL's own lookups during a save's read) is logged with the read or the inert line.
//   MISSED EVENTS (FIX-002 item 4). An event the loader classified but could not deliver raises its `missed` counter
//   (SDK-001 11.8, NOT DELIVERED). The core keeps the value it last saw (`seen_missed`: from `announce`, then from every
//   delivered event). On any delivered event whose `missed` has risen, the core first clears to whole grid (Idle) with one
//   WARN line `latitude-rows missed-event missed=<n> seen=<m> treated=whole-grid`, then steps by the event; so a lost
//   INIT_END, INIT_BEGIN or RESET never leaves a band or a verdict of another game in force. A lost load READY has no
//   delivered event after it until the next game, so the lookup path checks too (below).
//
// THE WATCH CHECK IN THE LOOKUP PATH (`lookup`, host.cpp). A lookup that would apply a band (the core is active and holds
//   one) first asks the loader's `map_state` (in memory, any thread, any context; measured at about 5 ns a call
//   natively against the loader's real host, against about 3 ns for the lookup itself: lib/latitude/INDEX.md). A lookup
//   that passes through anyway asks nothing: stock latitudes need no check. When the watch is not ON (the loader withdrew
//   it after the capability was announced: `slot-foreign`, `mod-dll-unloaded`), or map_state refused, the core is marked
//   dead for good (the loader never re-arms a withdrawn watch) with one WARN line `latitude-rows map-watch=<word>
//   after=announce treated=pass-through` (one builder with the announcement's line), and every lookup from then on passes through. When `missed` has risen since the
//   last event seen, the core clears to whole grid with the missed-event WARN line above and the lookup passes through;
//   the next delivered event steps it again. The check is made on every such lookup, never rate-limited: a lookup that
//   used a stale band in a network game would break CEF-002 item 3 for that plot, and a count- or frame-based limit
//   would allow exactly that between the miss and the check.
//
// TESTING: the state machine is `Core`, with an injected `Bridge` (tests/latitude/). `install`, the map handler and
//   `announce` are driven in the native tests through a fake HostApi that records the registration and delivers the
//   loader's events; tests/loader-hosted/ runs them through the loader's real module host and map watch.
// ---------------------------------------------------------------------------------------------------------------

#ifndef CIV4CEF_LATITUDE_LATITUDE_H
#define CIV4CEF_LATITUDE_LATITUDE_H

#include <stdint.h>

#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace latitude {

// The capability a running adapter announces (SDK-003 item 7).
extern const char* const kCapabilityId;  // "latitude-rows/1"

// The two interpolation formulas of the game DLLs found so far (FIX-002 Context).
enum FormulaKind : uint32_t {
    kSignedMinutes = 1,   // C2C
    kPercentDegrees = 2,  // stock Beyond the Sword
};

// ---- Row validation -------------------------------------------------------------------------------------------

// The outcome of one call of a row function, as the bridge reports it.
struct RowReading {
    CivmlStatus status;  // CIVML_OK; CIVML_ERR_NOT_FOUND (function not defined); anything else is a failed call
    int32_t     value;   // valid only when status is CIVML_OK
};

enum RowsOutcome : uint32_t {
    kWholeNoFunctions = 1,  // neither function defined: whole grid, silent
    kWholeDeclared = 2,     // both answered -1: whole grid, silent
    kWholePartial = 3,      // exactly one function defined: whole grid, one log line
    kWholeInvalid = 4,      // an answer pair outside 0 <= bottom < top < height: whole grid, one log line
    kWholeFailed = 5,       // a call was refused or raised: whole grid, one log line
    kBand = 6,              // a valid pair
    kWholeWrapped = 7,      // set by a read, never by evaluate_rows: the map wraps in Y, so the rows are not asked
};

struct Rows {
    RowsOutcome outcome;
    int32_t     bottom;  // valid for kBand (and filled when both answered, for the log)
    int32_t     top;
};

// FIX-002 Context: the pair is used only when 0 <= bottom < top < grid_height.
Rows evaluate_rows(RowReading bottom, RowReading top, int32_t grid_height);

// The log word of an outcome (`no-functions`, `declared-whole`, `partial`, `invalid-pair`, `read-failed`, `band`, `wrap-y`).
const char* outcome_word(RowsOutcome outcome);

// ---- Band mapping ---------------------------------------------------------------------------------------------

// The position of a plot row inside the band, 0 .. n-1: the row clamped to [bottom, top], minus bottom.
int32_t band_position(int32_t row, int32_t bottom_row, int32_t top_row);

// The value of the DLL's own formula over the band. `pos` is band_position, `rows` is n = top - bottom + 1 (at
// least 2), the latitudes are the map's, in degrees. The inputs must satisfy the bounds `Core` enforces on a read
// (kMaxGridHeight, kMaxLatitude), so no product overflows an int32_t.
int32_t signed_minutes(int32_t pos, int32_t rows, int32_t bottom_lat, int32_t top_lat);
int32_t percent_degrees(int32_t pos, int32_t rows, int32_t bottom_lat, int32_t top_lat);

// ---- The per-map cache and its state machine ------------------------------------------------------------------

constexpr int32_t kMaxGridHeight = 16384;  // a read of a taller grid is refused (whole grid)
constexpr int32_t kMaxLatitude = 360;      // |top_latitude|, |bottom_latitude| above this are refused

// What the core reads through the loader's Python bridge, injected so the state machine is tested without a loader.
struct Bridge {
    void* ctx;
    CivmlStatus (*map_info)(void* ctx, CivmlMapInfo* out);
    CivmlStatus (*mapscript_call)(void* ctx, const char* function, int32_t* result);
    // The loader's session gate (SDK-001 11.8): *verdict is CIVML_GATE_ACTIVE or CIVML_GATE_INERT on every return. The
    // core treats anything but an OK status with ACTIVE as inert; a null function is inert.
    CivmlStatus (*session_gate)(void* ctx, uint32_t* verdict);
    void (*log)(void* ctx, uint32_t level, const char* text);
};

// The values one read produced and `lookup` uses. Zero-initialised means "whole grid".
struct MapCache {
    bool        has_band;  // a valid pair is held (kBand)
    RowsOutcome outcome;
    int32_t     grid_width;
    int32_t     grid_height;
    int32_t     wrap_x;
    int32_t     wrap_y;
    int32_t     top_latitude;
    int32_t     bottom_latitude;
    int32_t     bottom_row;
    int32_t     top_row;
};

// Where the state machine stands since the last clearing.
enum Phase : uint32_t {
    kPhaseIdle = 0,           // no map known: process start, or after a RESET (a teardown)
    kPhaseAwaitInitPost,      // cleared before an init with no init data: the generation read is due
    kPhaseAwaitSetup,         // a new map decided without a read (init with data, an inert gate, a failed generation
                              // read): its READY is still due and reads nothing
    kPhaseAwaitCheck,         // a new map's generation read succeeded: the check is due at its READY
    kPhaseDone,               // the reads of this map are over
};

enum Origin : uint32_t { kOriginNone = 0, kOriginNewMap = 1, kOriginLoad = 2 };

struct Core {
    Bridge      bridge;
    FormulaKind kind;
    bool        armed;           // init() was called
    Phase       phase;
    Origin      origin;
    bool        active;          // the session gate's verdict for this game (FIX-002 item 8): false is inert, whole grid
    uint32_t    pending_lookups; // lookups made since the last clearing while a read was due
    uint32_t    reads;           // reads made (generation, load and check reads), for the tests and the log
    uint32_t    seen_missed;     // the loader's `missed` counter as last seen (announce, a delivered event, the lookup check)
    MapCache    cache;

    // Arm the core. Everything is "whole grid".
    void init(const Bridge& bridge_in, FormulaKind kind_in);

    // The loader's map events (CivmlMapEvent): INIT_BEGIN, INIT_END, RESET and READY with the loader's origin.
    void on_pre_init(bool has_init_data);   // INIT_BEGIN (has_init_data: CIVML_MAP_F_INIT_DATA)
    void on_post_init(bool has_init_data);  // INIT_END
    void on_pre_reset();                    // RESET: a teardown, with or without init data; there is no event after reset returns
    void on_ready(Origin ready_origin);     // READY: kOriginNewMap or kOriginLoad, as the loader classified it

    // The loader's `missed` counter, from a delivered event or from map_state in the lookup path. When it differs from
    // seen_missed (an event was classified and not delivered since), clear to whole grid (Idle), log one WARN line, take
    // the new value and return true; otherwise return false and change nothing.
    bool note_missed(uint32_t missed);

    // The detour's question. True and *out set (in the DLL's own units) when the band applies to this plot row;
    // false means pass through to the original function. Counts a lookup made while a read is due.
    bool lookup(int32_t plot_row, int32_t* out);

private:
    void clear(Origin new_origin, Phase new_phase);
    // One call of bridge.session_gate for the game that is starting; stores and returns the verdict. On inert it logs
    // the inert line and zeroes pending_lookups.
    bool ask_gate();
    // One read through the bridge into *out; false when a bridge call failed or was refused (one line logged). A quiet
    // read (the check) logs only a failure.
    bool pull(MapCache* out, bool quiet);
    void log(uint32_t level, const char* text) const;
};

// ---- The loader-facing half (HostApi, map watch, capability) -------------------------------------------------

// True when `api` offers every function the core needs (the Python bridge: capability_set, capability_withdraw,
// mapscript_call, map_info; the session gate; and the map watch: map_watch and map_state, ABI 1.3). An adapter disables
// itself otherwise.
bool bridge_available(const CivmlHostApi* api);

// The handler `install` registers with `map_watch`, exposed for the tests: it steps the process-wide core by the event
// (RESET, INIT_BEGIN, INIT_END, READY) and ignores an event it does not know or a struct too short to hold its fields.
void CIVML_CDECL on_map_event(CivmlModule* self, const CivmlMapEvent* event);

// Arm the process-wide core and register `on_map_event` with the loader's map watch. Returns CIVML_OK, or the failing
// status with *failed set to what failed ("bridge" or "map_watch"), and leaves the core dead (everything passes through).
// Announces nothing: the adapter calls `announce` from its `gamedll-ready` phase handler. Call once, from module_init, in
// context C. `failed` may be null.
CivmlStatus install(CivmlModule* self, const CivmlHostApi* api, FormulaKind kind, const char** failed);

// At `gamedll-ready` (context C): ask `map_state` whether the watch is ON. When it is, announce `latitude-rows/1` and
// return CIVML_OK, or the failing status with *failed set to "capability" (the core is then marked dead and passes
// everything through). When it is not (PENDING, UNAVAILABLE, or map_state refused), log one WARN line, mark the core
// dead, announce nothing and return CIVML_OK with *failed null: the module stays loaded and inert.
CivmlStatus announce(CivmlModule* self, const CivmlHostApi* api, const char** failed);

// The detour's question against the process-wide core (see Core::lookup). False before install. A lookup that would
// apply a band first asks the loader's map_state (THE WATCH CHECK IN THE LOOKUP PATH, above): a watch that is not ON
// marks the core dead, a `missed` that rose clears it, and either passes through.
bool lookup(int32_t plot_row, int32_t* out);

// Mark the process-wide core dead (an atomic store: every replacement and `lookup` then passes through, and
// process_core() reports an unarmed core) and withdraw the capability. The core is not zeroed, so a call still in
// flight, or a detour whose revert was stuck, never races a write. Safe to call when it was never announced, and twice.
void shutdown(CivmlModule* self, const CivmlHostApi* api);

// The process-wide core, for the tests and the adapter's own diagnostics (read-only use).
const Core& process_core();

}  // namespace latitude
}  // namespace civ4cef

#endif  // CIV4CEF_LATITUDE_LATITUDE_H

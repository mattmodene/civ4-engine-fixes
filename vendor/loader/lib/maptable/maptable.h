// lib/maptable/maptable.h
//
// Purpose: the generic half of a per-plot table that is rebuilt on the loader's map events (CML-006 items 1 to 3 and
//          6; CML-005 item 8a; owner decision E-D23: one map per table). Header-only, restricted subset
//          (no allocation, no library call, no global constructor: every type here is trivial, so a zero-initialised static
//          is a valid, empty, invalid table). It holds only what every such table needs and nothing a module decides:
//            - the valid flag; while it is false a reader passes through (`readable()`);
//            - the last `game` and `missed` values seen, so a lost event is noticed;
//            - clear-and-invalidate on the map-watch events RESET and READY of either origin (SDK-001 item 11.8, ABI 1.3), and
//              on any delivered event whose `missed` has risen;
//            - the stand-down while the map watch is not ON (CML-006 item 6; unavailable is never a disable): `arm()` takes an
//              answer and stands down on any but ON, and an ON answer given to `arm()` later lifts it (the one real case is an
//              early `arm()` that saw PENDING); `poll()` and `stand_down()` never lift it, because the loader never re-arms a
//              withdrawn watch (HOST-003 item 9);
//            - the overflow test against the capacity the module chose (CML-006 item 3: a refusal, never a clamp, for that
//              map only, lifted at the next RESET or READY).
//          It carries NO current-map test and NO map key (CML-006 item 2): a table describes the one map the
//          game plays, and a detour asks `readable()` and nothing else. It logs nothing and calls no host function: the
//          caller passes in what the loader reported and writes the one WARN line from the answer (so the line's wording and
//          the module's own constants stay the module's, CML-006 item 5).
//          Everything runs on the game thread (the loader's map events, the rebuild and the detours), so nothing is locked
//          or atomic (CML-006 item 4).
//
// THE USE (one table, in a module)
//   static civml::MapTable<int32_t, kMaxPlots> g_table;                // zero-initialised static, no constructor
//   module_init / `gamedll-ready` phase:
//       CivmlMapState ms = {sizeof ms};  api->map_state(self, &ms);    // a failed call: treat as not ON
//       g_table.arm(ms);                                               // stands down unless the watch is ON
//   the map handler (a CivmlMapEventFn, context C):
//       const civml::MapStep step = g_table.on_event(*event);          // clears and invalidates as above
//       if (step & civml::kStepMissed) { /* one WARN line */ }
//       if (event->event == CIVML_MAP_EV_READY && g_table.active()) {
//           if (g_table.begin_rebuild(width, height) == civml::kRebuildOverflow) { /* one WARN line, stay inert */ }
//           else { /* fill g_table.cells[...] from the module's derivation, or leave it for the owner's push */
//                  g_table.commit(); }
//       }
//   a push through the service bridge: begin_rebuild(width, height), fill cells, commit().
//   the detour:
//       if (!g_table.poll(current_map_state)) return original(...);   // not ON, a missed event, or invalid: pass through
//       return g_table.cells[index];
//   `poll` is the check a lookup that would apply the table makes before reading it, with a `map_state` answer taken just
//   then (CML-006 item 6: `missed` risen since the last event seen clears the table and leaves it invalid until the next
//   rebuild). A module that cannot afford the call per lookup uses `readable()` and accepts that a lost load READY, which
//   no later event follows, is noticed only at the next delivered event.
// Authors: Matt Modene (@mattmodene)

#ifndef CIVML_MAPTABLE_MAPTABLE_H
#define CIVML_MAPTABLE_MAPTABLE_H

#include <stddef.h>
#include <stdint.h>

#include "sdk/civml_sdk.h"

namespace civml {

// What `on_event` did, as bit flags.
typedef uint32_t MapStep;
constexpr MapStep kStepInvalidated = 1u;  // the table is now invalid and (for MapTable) cleared
constexpr MapStep kStepMissed = 2u;       // the event's `missed` was above the value last seen: events were lost
constexpr MapStep kStepIgnored = 4u;      // the event struct is too short to read, or the event is not one the loader defines

// The answer of `begin_rebuild`.
enum MapRebuild : uint32_t {
    kRebuildOk = 0,        // the grid fits the capacity; the caller may write the cells and then `commit`
    kRebuildOverflow = 1,  // the grid is larger than the capacity (CML-006 item 3): nothing was written; inert until the next RESET or READY
    kRebuildBadGrid = 2,   // a non-positive side, or a plot count that does not fit 32 bits: refused the same way
    kRebuildStoodDown = 3, // the watch is not ON, so the feature is inert: nothing to rebuild
};

// The state of one table without its storage. Trivial and zero-initialised by a static: not armed, invalid, not refused.
struct MapTableState {
    uint32_t seen_game;    // the loader's `game` as last seen (`arm`, a delivered event; `poll` keeps no `game`)
    uint32_t seen_missed;  // the loader's `missed` as last seen
    uint32_t plots;        // the plot count of the last accepted `begin_rebuild` (0 before one)
    bool     valid;        // the cells were rebuilt or pushed since the last clearing
    bool     refused;      // the current map overflowed the capacity (or was no grid): inert until the next RESET or READY
    bool     stood_down;   // the last `arm()` answer was not ON, or the watch stopped being ON (`poll`, `stand_down`): inert; only an ON answer to `arm()` lifts it

    // Take the loader's `map_state` answer at `gamedll-ready` (or whenever the module asks): stand down unless the watch is ON.
    // On ON, remember `game` and `missed` so a later rise is noticed. Returns whether the watch is ON. Does not touch `valid`.
    bool arm(const CivmlMapState& state) {
        if (state.watch != CIVML_MAPWATCH_ON) {
            stood_down = true;
            valid = false;
            return false;
        }
        stood_down = false;
        seen_game = state.game;
        seen_missed = state.missed;
        return true;
    }

    // Stand down (a `map_state` call that failed, or an answer that was not ON): every reader passes through. Only an ON answer given
    // to `arm()` lifts it; events and `poll` never do (the loader never re-arms a withdrawn watch).
    void stand_down() {
        stood_down = true;
        valid = false;
    }

    // True when the table may be rebuilt and read at all: the watch was ON and has not left it. The refusal of an overflowing map
    // does not clear this (the next READY may bring a smaller map); it only keeps `valid` false.
    bool active() const { return !stood_down; }

    // True when a reader may use the cells: valid, not refused, not stood down. Otherwise the reader passes through.
    bool readable() const { return valid && !refused && !stood_down; }

    // The loader's map event, delivered on the game thread. Records `game` and `missed`; on RESET and READY (either origin),
    // and on any event whose `missed` rose, the table becomes invalid and a refusal is lifted. Returns the MapStep flags. The
    // caller (or MapTable) clears the cells when kStepInvalidated is set. A stood-down table only notes the invalidation.
    MapStep on_event(const CivmlMapEvent& event) {
        if (event.struct_size < offsetof(CivmlMapEvent, missed) + sizeof(event.missed)) {
            return kStepIgnored;
        }
        MapStep step = 0;
        if (event.event != CIVML_MAP_EV_RESET && event.event != CIVML_MAP_EV_INIT_BEGIN &&
            event.event != CIVML_MAP_EV_INIT_END && event.event != CIVML_MAP_EV_READY) {
            return kStepIgnored;
        }
        if (event.missed != seen_missed) {
            step |= kStepMissed;
            seen_missed = event.missed;
        }
        seen_game = event.game;
        if ((step & kStepMissed) != 0 || event.event == CIVML_MAP_EV_RESET || event.event == CIVML_MAP_EV_READY) {
            valid = false;
            plots = 0;
            refused = false;
            step |= kStepInvalidated;
        }
        return step;
    }

    // The check of a lookup that would apply the table, against a `map_state` answer taken just then. Returns whether the cells may
    // be read now. A watch that is not ON stands the table down, and a later ON answer to `poll` does not lift it (the loader never re-arms a withdrawn watch; only `arm()` lifts a stand-down); a `missed`
    // that rose since the last event seen makes the table invalid. `*step` (may be null) receives the flags of what changed
    // (kStepInvalidated, kStepMissed), so a caller that owns storage can clear it.
    bool poll(const CivmlMapState& state, MapStep* step = nullptr) {
        MapStep done = 0;
        if (state.watch != CIVML_MAPWATCH_ON) {
            if (!stood_down) {
                done |= kStepInvalidated;
            }
            stand_down();
        } else if (state.missed != seen_missed) {
            seen_missed = state.missed;
            valid = false;
            plots = 0;
            done |= kStepMissed | kStepInvalidated;
        }
        if (step != nullptr) {
            *step = done;
        }
        return readable();
    }

    // The overflow test (CML-006 item 3) for the grid the module is about to describe. Accepts only a grid of at least one plot per
    // side whose plot count fits `capacity`; otherwise the table stays invalid and refused (for this map only, lifted by the next
    // RESET or READY) and nothing may be written. Does not clear cells and does not mark the table valid: `commit` does that after
    // the cells are written. `grid_plots` receives the plot count when given (0 on a refusal).
    MapRebuild begin_rebuild(int32_t width, int32_t height, uint32_t capacity, uint32_t* grid_plots = nullptr) {
        if (grid_plots != nullptr) {
            *grid_plots = 0;
        }
        if (stood_down) {
            return kRebuildStoodDown;
        }
        valid = false;
        plots = 0;
        if (width < 1 || height < 1) {
            refused = true;
            return kRebuildBadGrid;
        }
        const uint64_t count = static_cast<uint64_t>(static_cast<uint32_t>(width)) * static_cast<uint64_t>(static_cast<uint32_t>(height));
        if (count > 0xFFFFFFFFull) {
            refused = true;
            return kRebuildBadGrid;
        }
        if (count > capacity) {
            refused = true;
            return kRebuildOverflow;
        }
        refused = false;
        plots = static_cast<uint32_t>(count);
        if (grid_plots != nullptr) {
            *grid_plots = plots;
        }
        return kRebuildOk;
    }

    // The cells now describe the map `begin_rebuild` accepted (derived by the module, or pushed in full by the owner): the table is
    // valid. Refused after a refusal, a stand-down or without an accepted `begin_rebuild` (returns false and changes nothing).
    bool commit() {
        if (stood_down || refused || plots == 0) {
            return false;
        }
        valid = true;
        return true;
    }
};

// A table with its storage: `N` cells of a trivially destructible `T`, in the module's zero-initialised static data (no
// constructor, no heap). `N` is the module's named constant for the largest map it supports (CML-006 items 1 and 5).
template <typename T, uint32_t N>
struct MapTable {
    MapTableState state;
    T             cells[N];

    static constexpr uint32_t capacity() { return N; }

    bool arm(const CivmlMapState& map_state) {
        const bool on = state.arm(map_state);
        if (!on) {
            clear();
        }
        return on;
    }
    void stand_down() {
        state.stand_down();
        clear();
    }
    bool active() const { return state.active(); }
    bool readable() const { return state.readable(); }

    // Zero every cell. Not the validity: `on_event`, `poll` and `begin_rebuild` do both.
    void clear() {
        for (uint32_t i = 0; i < N; ++i) {
            cells[i] = T();
        }
    }

    MapStep on_event(const CivmlMapEvent& event) {
        const MapStep step = state.on_event(event);
        if ((step & kStepInvalidated) != 0) {
            clear();
        }
        return step;
    }

    bool poll(const CivmlMapState& map_state, MapStep* step = nullptr) {
        MapStep done = 0;
        const bool ok = state.poll(map_state, &done);
        if ((done & kStepInvalidated) != 0) {
            clear();
        }
        if (step != nullptr) {
            *step = done;
        }
        return ok;
    }

    // Test the grid against N and, when it fits, clear the cells for the rebuild. On a refusal the cells are untouched (they were
    // cleared when the table was invalidated) and nothing is written beyond N, ever.
    MapRebuild begin_rebuild(int32_t width, int32_t height, uint32_t* grid_plots = nullptr) {
        const MapRebuild r = state.begin_rebuild(width, height, N, grid_plots);
        if (r == kRebuildOk) {
            clear();
        }
        return r;
    }

    bool commit() { return state.commit(); }
};

}  // namespace civml

#endif  // CIVML_MAPTABLE_MAPTABLE_H

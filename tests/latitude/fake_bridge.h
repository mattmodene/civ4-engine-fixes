// tests/latitude/fake_bridge.h
//
// Purpose: a scripted Python bridge for the native tests of lib/latitude: the map the game "holds" (CivmlMapInfo), the
//          two row functions' answers, and a record of every call the core made and every line it logged. Hosted
//          test code, not part of any DLL (it uses the C library).
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_TESTS_LATITUDE_FAKE_BRIDGE_H
#define CIV4CEF_TESTS_LATITUDE_FAKE_BRIDGE_H

#include <stdint.h>
#include <string.h>

#include "lib/latitude/latitude.h"

struct ScriptedGame {
    // What the game answers.
    CivmlMapInfo info = {};
    CivmlStatus  info_status = CIVML_OK;
    CivmlStatus  bottom_status = CIVML_OK;  // OK, NOT_FOUND, or a failure
    int32_t      bottom_value = -1;
    CivmlStatus  top_status = CIVML_OK;
    int32_t      top_value = -1;

    // What the session gate answers (SDK-001 11.8): the verdict is written whatever the status.
    CivmlStatus gate_status = CIVML_OK;
    uint32_t    gate_verdict = CIVML_GATE_ACTIVE;

    // What the core did.
    uint32_t gate_calls = 0;
    uint32_t seq = 0;            // calls made so far (gate and reads), in order
    uint32_t gate_seq = 0;       // the value of seq at the last gate call
    uint32_t first_read_seq = 0; // the value of seq at the first read call (0: none yet)
    uint32_t info_calls = 0;
    uint32_t bottom_calls = 0;
    uint32_t top_calls = 0;
    uint32_t other_calls = 0;
    struct Line {
        uint32_t level;
        char     text[256];
    };
    Line     lines[16] = {};
    uint32_t line_count = 0;

    ScriptedGame() {
        info.struct_size = sizeof(CivmlMapInfo);
        info.grid_width = 96;
        info.grid_height = 136;
        info.top_latitude = 90;
        info.bottom_latitude = -90;
    }

    // A game whose map script declares the rows [bottom, top].
    void declare(int32_t bottom, int32_t top) {
        bottom_status = CIVML_OK;
        bottom_value = bottom;
        top_status = CIVML_OK;
        top_value = top;
    }
    uint32_t calls() const { return info_calls + bottom_calls + top_calls + other_calls; }
    bool logged(const char* needle) const {
        for (uint32_t i = 0; i < line_count && i < sizeof lines / sizeof lines[0]; ++i) {
            if (strstr(lines[i].text, needle) != nullptr) {
                return true;
            }
        }
        return false;
    }
    uint32_t lines_at(uint32_t level) const {
        uint32_t n = 0;
        for (uint32_t i = 0; i < line_count && i < sizeof lines / sizeof lines[0]; ++i) {
            n += lines[i].level == level ? 1u : 0u;
        }
        return n;
    }
    void forget_calls() {
        info_calls = bottom_calls = top_calls = other_calls = 0;
        gate_calls = 0;
        seq = gate_seq = first_read_seq = 0;
        line_count = 0;
    }

    civ4cef::latitude::Bridge bridge() {
        civ4cef::latitude::Bridge b;
        b.ctx = this;
        b.map_info = &ScriptedGame::map_info_fn;
        b.mapscript_call = &ScriptedGame::call_fn;
        b.session_gate = &ScriptedGame::gate_fn;
        b.log = &ScriptedGame::log_fn;
        return b;
    }

    static CivmlStatus CIVML_CDECL gate_fn(void* ctx, uint32_t* verdict) {
        ScriptedGame* g = static_cast<ScriptedGame*>(ctx);
        ++g->gate_calls;
        g->gate_seq = ++g->seq;
        *verdict = g->gate_verdict;
        return g->gate_status;
    }
    void note_read() {
        ++seq;
        if (first_read_seq == 0) {
            first_read_seq = seq;
        }
    }
    static CivmlStatus CIVML_CDECL map_info_fn(void* ctx, CivmlMapInfo* out) {
        ScriptedGame* g = static_cast<ScriptedGame*>(ctx);
        g->note_read();
        ++g->info_calls;
        if (g->info_status != CIVML_OK) {
            return g->info_status;
        }
        *out = g->info;
        out->struct_size = sizeof(CivmlMapInfo);
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL call_fn(void* ctx, const char* function, int32_t* result) {
        ScriptedGame* g = static_cast<ScriptedGame*>(ctx);
        g->note_read();
        if (strcmp(function, "getLatitudeBottomRow") == 0) {
            ++g->bottom_calls;
            *result = g->bottom_value;
            return g->bottom_status;
        }
        if (strcmp(function, "getLatitudeTopRow") == 0) {
            ++g->top_calls;
            *result = g->top_value;
            return g->top_status;
        }
        ++g->other_calls;
        return CIVML_ERR_NOT_FOUND;
    }
    static void CIVML_CDECL log_fn(void* ctx, uint32_t level, const char* text) {
        ScriptedGame* g = static_cast<ScriptedGame*>(ctx);
        if (g->line_count < sizeof g->lines / sizeof g->lines[0]) {
            g->lines[g->line_count].level = level;
            strncpy(g->lines[g->line_count].text, text, sizeof g->lines[0].text - 1);
        }
        ++g->line_count;
    }
};

// The loader's READY for a core that saw every event of the game: the loader's classifier (civ4-mod-loader core/mapwatch.h)
// calls a setupGraphical return NEW_MAP while a new map is open (an INIT_BEGIN since the last READY or RESET), and LOAD
// otherwise. For a core that missed no event, "a new map is open" is exactly "the core is between its init's pre-call and
// READY", so the tests that follow the exe's own order state the event this way; a test of a READY the classifier sends
// after a missed event calls Core::on_ready with the origin itself.
inline void ready(civ4cef::latitude::Core* c) {
    using namespace civ4cef::latitude;
    const bool open = c->phase == kPhaseAwaitInitPost || c->phase == kPhaseAwaitSetup || c->phase == kPhaseAwaitCheck;
    c->on_ready(open ? kOriginNewMap : kOriginLoad);
}

#endif  // CIV4CEF_TESTS_LATITUDE_FAKE_BRIDGE_H

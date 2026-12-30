// modules/minimap/core/fill_trace.h
//
// Purpose: the test-build-only fill and texture trace (FIX-001 ledger rows 15 and 24). It answers two
//          questions the in-game session cannot settle from the release log:
//            row 15: who calls the engine's fill (the caller's return address, whether the engine's create is on the
//                    stack, the raw shade word, the raw rectangle and the terrain's vertex counts) for EVERY fill, so a
//                    direct full-rebuild caller (the developer console command ReBuildTerrain, the debug menu item
//                    Rebuild Terrain Light) is seen the first time it runs, on any build;
//            row 24: the state of the engine's device texture behind a minimap texture (the holder's texture, its
//                    renderer data, the device texture pointer, the device size and the fallback flag), after each
//                    create and at each fill, with a later reading that shows a device reset or a resolution change.
//          Everything here is a pure formatter or a decision over values the module's glue reads through the same guarded
//          view every other unit uses (EngineMemory: a failed read is `unreadable` in the line, never a fault). The
//          module's thunks (module.cpp) call it; this unit holds no platform header, writes no engine memory and calls no
//          engine function.
//          Compiled only when CIV4CEF_TEST_BUILD is defined (`make build TEST_BUILD=1`, never a release). The marker
//          `CIV4CEF-TEST-TRACE` is on tools/check-no-oracle.py's list, so a DLL holding this code fails `make check-no-oracle`.
// Authors: Matt Modene (@mattmodene)
//
// Engine facts, all [binary: GOG exe] (static read of 2026-12-02; the call sites are recorded in docs/minimap-engine-findings.md); offsets and
// RVAs are facts, not bytes of the exe:
//   - the fill has three call sites: in create (return address RVA 0x7a266), in the function behind the console command
//     ReBuildTerrain (0x435d6) and in the one behind the debug-menu item Rebuild Terrain Light (0x45615). RVA = VA - 0x400000.
//     These RVAs are GOG's; another build (Steam) has other ones, so the line prints the label only on an exact match and the
//     raw RVA always.
//   - the fill's holder argument H: tex = [H+4], renderer data = [tex+0x24], device texture = [data+0x50], device width and
//     height = [data+0x54] and [data+0x58], the fallback flag byte = [data+0x60].
//   - the terrain's vertex counts A = [T+0x50] and B = [T+0x54], T = [[[G]+0x8c]+4] (G the terrain-graphics global).
//   - the engine's `create` keeps the holder's texture in [H+4] and a fill that create calls runs inside it.
//
// The caller's return address: the loader's detour is an `E9 rel32` entry patch (hook/trampoline.h, civml_entry_patch), a jump
// and not a call, so at the thunk's first instruction [esp] is still the engine caller's return address, which is what
// __builtin_return_address(0) reads in the thunk (module.cpp).

#ifndef CIV4CEF_MINIMAP_FILL_TRACE_H
#define CIV4CEF_MINIMAP_FILL_TRACE_H

#ifdef CIV4CEF_TEST_BUILD

#include <stdint.h>

#include "modules/minimap/core/engine_inputs.h"

namespace civ4cef {
namespace minimap {

// Field offsets (see above).
constexpr uint32_t kTraceHolderTexture = 0x4;     // of the fill's holder
constexpr uint32_t kTraceTextureData = 0x24;      // of the texture: the renderer data
constexpr uint32_t kTraceDataDevice = 0x50;       // of the renderer data: the device texture
constexpr uint32_t kTraceDataWidth = 0x54;
constexpr uint32_t kTraceDataHeight = 0x58;
constexpr uint32_t kTraceDataFallback = 0x60;     // a byte; read as the low byte of the word there
constexpr uint32_t kTraceGraphicsHolder = 0x8c;   // of the terrain-graphics object: the holder (engine_inputs.h)
constexpr uint32_t kTraceHolderTerrain = 0x4;     // of that holder: the terrain heightfield T
constexpr uint32_t kTraceVerticesA = 0x50;        // of T
constexpr uint32_t kTraceVerticesB = 0x54;

// The three fill callers' return RVAs on the GOG build (call site + 5, minus the image base 0x400000).
constexpr uint32_t kTraceRvaRebuildTerrain = 0x435d6;
constexpr uint32_t kTraceRvaRebuildTerrainLight = 0x45615;
constexpr uint32_t kTraceRvaCreate = 0x7a266;

// The rate limits (see trace_fill): a fill from outside create is the rare, interesting one.
constexpr uint32_t kTraceDirectFirst = 64;   // direct-caller fills logged in full, then every 16th
constexpr uint32_t kTraceCreateFirst = 8;    // in-create fills logged in full, then every 64th
constexpr uint32_t kTraceGapMs = 30000;      // a fill this long after the previous one logs the texture state again

// One engine word read: a value, a failed read, or not applicable (the pointer chain ended at 0 before it).
enum class WordState : uint8_t { Unreadable = 0, Value, NotApplicable };
struct Word {
    WordState state;
    uint32_t  value;
};

struct TexState {
    Word tex, data, dev, width, height, flag;
};

// Reads the chain holder -> texture -> renderer data -> {device, width, height, flag}, stopping at a null pointer (the later
// fields are NotApplicable) or a failed read (Unreadable). Reads only.
TexState read_tex_state(const EngineMemory& mem, uint32_t holder);

struct VertexCounts {
    Word a, b;
};
// A and B through the terrain-graphics global's address `terrain_global` (0: both Unreadable).
VertexCounts read_vertex_counts(const EngineMemory& mem, uint32_t terrain_global);

// The label of a caller RVA on the GOG build: "rebuild-terrain", "rebuild-terrain-light" or "create"; "none" otherwise.
const char* trace_caller_label(uint32_t rva);

struct FillCall {
    uint32_t     n;               // fills seen, from 1
    uint32_t     k;               // fills seen of its own kind (in create or direct), from 1
    bool         rva_ok;          // the return address lies inside the exe image
    uint32_t     caller;          // the RVA when rva_ok, else the raw address
    bool         in_create;       // the engine's create (our create thunk) is on the stack
    uint32_t     shade;           // the raw 32-bit word
    uint32_t     x0, x1, y0, y1;  // the raw rectangle
    VertexCounts counts;
};

// What the texture line says about why it was written, and the extras that go with it.
enum class TraceWhy : uint8_t { None = 0, First, Rate, Changed, AfterGap, Create };
// The fields compared between two readings of the texture state (bits of TexNote::changed).
constexpr uint32_t kTraceChData = 1u, kTraceChDev = 2u, kTraceChWidth = 4u, kTraceChHeight = 8u, kTraceChFlag = 16u;
constexpr uint32_t kTraceFieldCount = 5;

struct TexNote {
    TraceWhy why;
    uint32_t changed;      // kTraceCh* bits: fields that differ from the last reading that had them (any `why`)
    bool     has_prev;     // `prev_dev` is the device pointer last seen (why == Changed)
    uint32_t prev_dev;
    bool     has_gap;      // `gap_ms` is the time since the previous fill (why == AfterGap)
    uint32_t gap_ms;
    bool     has_create;   // create-end lines: `took` and `fills_in_create` are set
    bool     took;         // the create took over (the module's own create ran)
    uint32_t fills_in_create;  // fills that reached the fill thunk during this create (0 and took: the direct route drew itself)
};

// The word of a TraceWhy.
const char* trace_why_word(TraceWhy w);

// The lines, NUL-terminated and cut at `capacity` (each is well under the loader's 256-character line):
//   CIV4CEF-TEST-TRACE fill n=<n> k=<k> caller-rva=0x<8 hex> label=<word> in-create=<0|1> shade=0x<8 hex> x0=<u> x1=<u> y0=<u> y1=<u> A=<u|unreadable|n/a> B=<...>
//   (a caller outside the image reads `caller-va=0x<8 hex> label=outside-image` instead of `caller-rva=` and `label=`)
//   CIV4CEF-TEST-TRACE tex at=<fill|create-end> <n=<n>|creates=<c>> why=<word> holder=0x<8 hex> tex=<h> data=<h> data-set=<yes|no|unreadable|n/a>
//       dev=<h> dev-w=<u> dev-h=<u> flag=<h> [changed=<data,dev,w,h,flag subset>] [prev-dev=<h>] [gap-ms=<u>] [took=<0|1> fills-in-create=<u>]
//   where <h> is 0x<8 hex>, `unreadable` or `n/a`, and a field is n/a only when a pointer before it in the chain is 0.
void format_fill_call(const FillCall& c, char* out, uint32_t capacity);
void format_tex_state(const char* at, uint32_t n, uint32_t holder, const TexState& s, const TexNote& note, char* out, uint32_t capacity);

// The trace's own counters and memory (static storage in module.cpp, constant-initialised).
struct FillTrace {
    uint32_t fills = 0;         // fills seen
    uint32_t create_fills = 0;  //   of them with the engine's create on the stack
    uint32_t direct_fills = 0;  //   of them without
    uint32_t creates = 0;       // creates seen
    bool     known[5] = {};     // per compared field (kTraceCh* order: data, dev, width, height, flag): a reading was seen
    uint32_t last[5] = {};      //   and its value; an unreadable or n/a reading neither changes nor forgets it
    bool     tick_known = false;
    uint32_t last_ms = 0;       // the tick of the previous fill
};

// What to write for one fill.
struct FillDecision {
    bool     call_line;  // the fill line is due
    TexNote  note;       // note.why != None: the texture line is due, with these extras
    uint32_t k;          // the fill's count among its own kind
};

// The caller's return address `va` against the exe image [base, base + size): true and `*out` = the RVA when inside (base 0 or
// size 0: never inside), else false and `*out` = `va`.
bool trace_caller_rva(uint32_t va, uint32_t base, uint32_t size, uint32_t* out);

// Counts one fill and decides. why: First for the first fill of its kind (extras still say what changed); else Changed when any
// compared field (renderer data pointer, device pointer, device width and height, fallback flag) differs from the last reading
// that had it, else AfterGap, else Rate when the fill line is due. The fill line is due for the first kDirectFirst direct-caller fills and every 16th after, and
// the first kTraceCreateFirst in-create fills and every 64th after: the FIRST fill of either kind is always logged. The texture
// line goes with every fill line (why First or Rate), and also without one when the device pointer differs from the last one
// seen (Changed, with the previous value) or the previous fill was kTraceGapMs or more ago (AfterGap): a reset or a resolution
// change between two logged fills is thus compared, without a line for every fill. Updates `*t` (the last device pointer and tick).
FillDecision trace_fill(FillTrace* t, bool in_create, const TexState& s, uint32_t now_ms);

// A create finished: counts it, remembers the device pointer so the next fill is compared with it, and returns the count.
uint32_t trace_create_end(FillTrace* t, const TexState& s);

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_TEST_BUILD

#endif  // CIV4CEF_MINIMAP_FILL_TRACE_H

// modules/minimap/module.cpp
//
// Purpose: the four exports of the minimap module (CEF-001 item 2; SDK-001 11.3) and its descriptor. The
//          descriptor carries the classification of CEF-002 item 5, `presentation` and `derived`, with the
//          reason in modules/minimap/README.md (CEF-002 item 4). The lifecycle is the shell's
//          (modules/minimap/core/shell.h) and what the two engine functions do is the takeover's
//          (modules/minimap/core/takeover.h); this file hands them the loader's handle and table, the
//          compiled-in signature lookup and the platform operations of engine_glue.h, and holds the two
//          replacement functions, which are one-line thunks into the takeover. No platform header, no hooking
//          code: the module places its detours only by registering them with the loader (`detour`), which
//          verifies, claims, applies and reverts them.
// Authors: Matt Modene (@mattmodene)

#include "vendor/loader/lib/fixkit/text.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "modules/minimap/core/lightmap.h"
#include "modules/minimap/core/mod_exports.h"
#include "modules/minimap/core/shell.h"
#include "modules/minimap/core/takeover.h"
#include "modules/minimap/core/build_gates.h"
#include "modules/minimap/engine_glue.h"
#ifdef CIV4CEF_TEST_BUILD
#include "modules/minimap/core/fill_trace.h"
#include "modules/minimap/core/oracle.h"
#include "modules/minimap/core/oracle_engine.h"
#include "modules/minimap/core/probe.h"
#endif
#include "vendor/loader/sdk/civml_sdk.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace {

// The descriptor, in the module's static storage (SDK-001 11.4). Constant-initialised.
//  - target_kind: the exe. The fix hooks the exe's two texture functions. It writes nothing in the mod's DLL; it
//    only looks up and calls four of the mod DLL's exported accessors (the grid size), as the exe does.
//  - effect and state: CEF-002 item 5. `presentation` because it changes only what the minimap texture
//    shows and no value any game rule reads; `derived` because the one thing it learns about the map (an
//    optional row band) is re-derived at load from the map script, and it keeps no state of its own.
//  - needs: none. `code-ready` and `d3d-ready` carry no bit (SDK-001 11.5): both shims deliver them, and the
//    module waits for them in its phase handler.
//  - mod_scope: null, any mod (the fix is mod-agnostic, CEF-003).
//  - abi_required: 1.7, spelled out and not CIVML_ABI_VERSION: the minor that has `data_claim` and `data_write`, through
//    which the module claims and writes the scale global (SDK-001 11.11); a re-vendored header at a later minor does not
//    raise the minimum. The module also announces the capability `map-rows/1` (capability_set and capability_withdraw)
//    and calls log, option_get, host_info, export_find, site_verify, detour and request_disable.
constexpr uint32_t kAbiRequired = (CIVML_ABI_MAJOR << 16) | 7u;

const CivmlModuleDescriptor kDescriptor = {
    sizeof(CivmlModuleDescriptor),
    kAbiRequired,
    civ4cef::minimap::kModuleName,
    "0.1.0",
    CIVML_TARGET_EXE,
    CIVML_EFFECT_PRESENTATION,
    CIVML_STATE_DERIVED,
    0u,
    nullptr,
};

// The one module state. Constant-initialised objects: no constructor runs in this DLL.
constinit civ4cef::minimap::Shell      g_shell;
constinit civ4cef::minimap::Takeover   g_takeover;
constinit civ4cef::minimap::ModExports g_exports;

// The valued capability `map-rows/1` (SDK-003 item 7; FIX-001 item 10): the largest grid height, in rows, this module handles.
// The value is the largest grid side the lightmap accepts, kMaxGridSide (core/lightmap.h): the terrain has 16 * (grid + 1) + 1
// vertices a side and the lightmap takes at most 8192, so 510. The size policy's kMaxInput (65535) is NOT the handled maximum:
// a grid past 510 is refused at the vertex check of the fill (blank minimap). It is NOT a configuration key. What was verified in
// game (400 rows) is evidence in FIX-001, not the announced limit.
constexpr const char* kMapRowsCapability = "map-rows/1";
constexpr int32_t     kMapRowsSupported = static_cast<int32_t>(civ4cef::minimap::kMaxGridSide);
bool                  g_map_rows_announced = false;  // set only by a successful capability_set; shutdown withdraws only then

// Announces map-rows/1 once the fix can actually run: the detours are registered, the module is not disabled and the mod DLL's
// four accessors resolved (the caller checks the last). The descriptor asks ABI 1.7, so the loader has refused a core
// that does not offer it before init and capability_set is always in the table. A
// refusal is a WARN only and never disables the module (CML-004): the fix itself is unaffected.
void announce_map_rows() {
    using namespace civ4cef::minimap;
    const CivmlHostApi* api = g_shell.api;
    if (api->capability_set == nullptr) {  // api is set: hooks_registered
        return;
    }
    const CivmlStatus status = api->capability_set(g_shell.self, kMapRowsCapability, CIVML_CAPABILITY_F_VALUED, kMapRowsSupported);
    g_map_rows_announced = status == CIVML_OK;
    if (!g_map_rows_announced) {
        g_shell.log(CIVML_LOG_WARN, "map-rows refused");
    }
}

// Where the loader writes the engine's own create and fill when it applies the detours (the SDK's
// `original_out`: the module's static storage, valid for the process).
void* g_create_original = nullptr;
void* g_fill_original = nullptr;

#ifdef CIV4CEF_TEST_BUILD
// TEST BUILDS ONLY (never compiled in a release: check-no-oracle holds that): the fill and texture trace of FIX-001 rows 15 and 24
// (core/fill_trace.h). The create thunk counts the engine's create in and out (`g_in_create`, one thread), so a fill that runs
// while it is on the stack is a create's own and any other is a direct caller's, on any build. All reads go through the guarded view.
civ4cef::minimap::FillTrace g_trace;
uint32_t                    g_in_create = 0;
uint32_t                    g_create_fills = 0;  // fills that reached the fill thunk during the create now running

void trace_fill_hook(uint32_t return_address, void* holder, uint32_t x0, uint32_t x1, uint32_t y0, uint32_t y1, uint32_t shade) {
    using namespace civ4cef::minimap;
    const EngineMemory mem = {&glue_view, nullptr};
    const uint32_t     h = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(holder));
    const bool         in_create = g_in_create != 0;
    if (in_create) {
        ++g_create_fills;
    }
    const TexState     tex = read_tex_state(mem, h);
    const FillDecision d = trace_fill(&g_trace, in_create, tex, glue_tick_ms());
    char               line[240];
    if (d.call_line) {
        FillCall c = {};
        c.n = g_trace.fills;
        c.k = d.k;
        c.rva_ok = trace_caller_rva(return_address, g_shell.image.base, g_shell.image.size, &c.caller);
        c.in_create = in_create;
        c.shade = shade;
        c.x0 = x0;
        c.x1 = x1;
        c.y0 = y0;
        c.y1 = y1;
        c.counts = read_vertex_counts(mem, g_shell.globals_located ? g_shell.globals.terrain : 0u);
        format_fill_call(c, line, sizeof line);
        g_shell.log(CIVML_LOG_INFO, line);
    }
    if (d.note.why != TraceWhy::None) {
        format_tex_state("fill", g_trace.fills, h, tex, d.note, line, sizeof line);
        g_shell.log(CIVML_LOG_INFO, line);
    }
}

void trace_create_end_hook(void* holder, uint32_t taken_before) {
    using namespace civ4cef::minimap;
    const EngineMemory mem = {&glue_view, nullptr};
    const uint32_t     h = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(holder));
    const TexState     tex = read_tex_state(mem, h);
    const uint32_t     n = trace_create_end(&g_trace, tex);
    TexNote            note = {};
    note.why = TraceWhy::Create;
    note.has_create = true;
    note.took = g_takeover.creates_taken != taken_before;
    note.fills_in_create = g_create_fills;
    char line[240];
    format_tex_state("create-end", n, h, tex, note, line, sizeof line);
    g_shell.log(CIVML_LOG_INFO, line);
}
#endif

// The two replacement functions the engine reaches through the loader's detours: stdcall, as the engine's own.
void CIVML_STDCALL create_thunk(void* holder, uint32_t shade) {
#ifdef CIV4CEF_TEST_BUILD
    const uint32_t taken_before = g_takeover.creates_taken;
    ++g_in_create;
    g_create_fills = 0;
#endif
    g_takeover.on_create(holder, shade);
#ifdef CIV4CEF_TEST_BUILD
    --g_in_create;
    trace_create_end_hook(holder, taken_before);
#endif
}

void CIVML_STDCALL fill_thunk(void* holder, uint32_t x0, uint32_t x1, uint32_t y0, uint32_t y1, uint32_t shade) {
#ifdef CIV4CEF_TEST_BUILD
    // The detour is a jump, so [esp] at entry is the engine caller's return address (core/fill_trace.h).
    trace_fill_hook(static_cast<uint32_t>(reinterpret_cast<uintptr_t>(__builtin_return_address(0))), holder, x0, x1, y0, y1, shade);
#endif
    g_takeover.on_fill(holder, x0, x1, y0, y1, shade);
}

// The functions the module acts on, one table (shell.h): the two mandatory detours, create first, then the direct create's six
// optional windows (all verified or none; a miss is the scale route, never a disable). The places are the shell's kFn constants.
const civ4cef::minimap::EngineFn kFns[] = {
    {civ4cef::minimap::kWindowCreate, civ4cef::minimap::FnGroup::Mandatory, civ4cef::minimap::kGateCreate,
     reinterpret_cast<void*>(&create_thunk), &g_create_original},
    {civ4cef::minimap::kWindowFill, civ4cef::minimap::FnGroup::Mandatory, civ4cef::minimap::kGateFill,
     reinterpret_cast<void*>(&fill_thunk), &g_fill_original},
    {civ4cef::minimap::kWindowCreateTail, civ4cef::minimap::FnGroup::DirectCreate, civ4cef::minimap::kGateDirect, nullptr, nullptr},
    {civ4cef::minimap::kWindowWrap, civ4cef::minimap::FnGroup::DirectCreate, civ4cef::minimap::kGateDirect, nullptr, nullptr},
    {civ4cef::minimap::kWindowCtor, civ4cef::minimap::FnGroup::DirectCreate, civ4cef::minimap::kGateDirect, nullptr, nullptr},
    {civ4cef::minimap::kWindowFactory, civ4cef::minimap::FnGroup::DirectCreate, civ4cef::minimap::kGateDirect, nullptr, nullptr},
    {civ4cef::minimap::kWindowManager, civ4cef::minimap::FnGroup::DirectCreate, civ4cef::minimap::kGateDirect, nullptr, nullptr},
    {civ4cef::minimap::kWindowKindOf, civ4cef::minimap::FnGroup::DirectCreate, civ4cef::minimap::kGateDirect, nullptr, nullptr},
#ifdef CIV4CEF_TEST_BUILD
    // The oracle's three windows (test builds only; their stems carry the `testbuild-` prefix a release table does not hold).
    {"testbuild-oracle-fill-sampler-call", civ4cef::minimap::FnGroup::Oracle, civ4cef::minimap::kGateOracle, nullptr, nullptr},
    {"testbuild-oracle-terrain-sampler", civ4cef::minimap::FnGroup::Oracle, civ4cef::minimap::kGateOracle, nullptr, nullptr},
    {"testbuild-oracle-terrain-normal-cache", civ4cef::minimap::FnGroup::Oracle, civ4cef::minimap::kGateOracle, nullptr, nullptr},
#endif
};
#ifdef CIV4CEF_TEST_BUILD
static_assert(sizeof kFns / sizeof kFns[0] == civ4cef::minimap::kFnBuilder + 1, "the table's places are the shell's constants");
#else
static_assert(sizeof kFns / sizeof kFns[0] == civ4cef::minimap::kFnKindOf + 1, "the table's places are the shell's constants");
#endif

#ifdef CIV4CEF_TEST_BUILD
// TEST BUILDS ONLY (never compiled in a release: check-no-oracle holds that). After the first completed fill the oracle
// runs once, bound to the engine's own sampler and cache builder (oracle_engine.h), and logs its one line, or the one
// reason it did not run.
// TEST BUILDS ONLY: the Steam probe (probe.h). At code-ready, when the player sets `probe-scan = true` (the 16-aligned offsets
// of each whole-function window, the one anchored rva of each in-function window) or `probe-scan = full` (every offset of every
// window), the in-memory `.text` is hash-matched (the loader's read-only site_verify) against each of the nine GOG windows, the matches
// are counted, the call targets of the matched windows are followed, and one line per window and per edge is logged: names,
// addresses and counts only, with a progress line at each tenth of a window's scan and the elapsed time at the end, so a long
// scan can be told from a hang. It writes nothing and calls nothing in the engine.
bool probe_hit(void*, const CivmlWindow& window, uint32_t rva) {
    CivmlWindow moved = window;
    moved.rva = rva;
    CivmlSite site = {};
    site.struct_size = sizeof site;
    site.image = CIVML_IMAGE_EXE;
    site.kind = CIVML_SITE_WINDOW;
    site.window = &moved;
    void* address = nullptr;
    return g_shell.api->site_verify(g_shell.self, &site, &address) == CIVML_OK;
}

// One window's scan context: its name and the time the whole probe started.
struct ProbeProgress {
    const char* name;
    uint32_t    start_ms;
};

void probe_progress(void* context, uint32_t percent) {
    const ProbeProgress* p = static_cast<const ProbeProgress*>(context);
    civml::Text<160> line;
    line.put(" probe progress window=");
    line.put(p->name);
    line.put_u32(" percent=", percent);
    line.put_u32(" elapsed-ms=", civ4cef::minimap::glue_tick_ms() - p->start_ms);
    g_shell.log(CIVML_LOG_INFO, line.buf);
}

void probe_run() {
    using namespace civ4cef::minimap;
    char    value[8] = {};
    uint32_t len = 0;
    if (g_shell.api->option_get(g_shell.self, "probe-scan", value, sizeof value, &len) != CIVML_OK || len != 4) {
        return;
    }
    const bool full = value[0] == 'f' && value[1] == 'u' && value[2] == 'l' && value[3] == 'l';
    if (!full && !(value[0] == 't' && value[1] == 'r' && value[2] == 'u' && value[3] == 'e')) {
        return;
    }
    const EngineMemory mem = {&glue_view, nullptr};
    civml::TextRange text = {};
    if (!find_text_section(mem, g_shell.image.base, g_shell.image.size, &text)) {
        g_shell.log(CIVML_LOG_WARN, "CIV4CEF-TEST-PROBE not run: the .text section was not found");
        return;
    }
    civml::Text<160> start;
    start.put("CIV4CEF-TEST-PROBE start base=");
    start.put_hex(nullptr, g_shell.image.base);
    start.put_hex(" text-rva=", text.rva);
    start.put_u32(" text-size=", text.size);
    start.put_u32(" windows=", kProbeWindows);
    start.put(full ? " scan=every-offset" : " scan=aligned16+anchored");
    start.put(" (progress is logged at each tenth of a window's scan)");
    g_shell.log(CIVML_LOG_INFO, start.buf);
    const uint32_t start_ms = glue_tick_ms();
    const CivmlWindow* windows[kProbeWindows] = {};
    ProbeHit           hits[kProbeWindows] = {};
    for (uint32_t i = 0; i < kProbeWindows; ++i) {
        windows[i] = civml_sig_find("gog-4a0c27e6", probe_window_name(i));
        ProbeProgress      progress = {probe_window_name(i), start_ms};
        const ProbeMatch   match = {&probe_hit, &progress, &probe_progress};  // probe_hit ignores its context
        civml::Text<160> line;
        line.put(" probe window=");
        line.put(probe_window_name(i));
        const char*        how = full ? "every-offset" : "aligned16";
        if (windows[i] != nullptr) {
            const char*        anchor = probe_anchor_name(i);
            const CivmlWindow* ref = anchor != nullptr ? civml_sig_find("gog-4a0c27e6", anchor) : nullptr;
            const CivmlWindow* here = anchor != nullptr ? civml_sig_find("steam-53869b61", anchor) : nullptr;
            uint32_t           at = 0;
            if (!full && anchor != nullptr && ref != nullptr && here != nullptr &&
                probe_anchored_rva(windows[i]->rva, ref->rva, here->rva, &at)) {
                how = "anchored";  // one rva: no uniqueness is claimed for an in-function window
                if (probe_hit(nullptr, *windows[i], at)) {
                    hits[i] = {1, at};
                }
            } else {
                hits[i] = probe_scan(match, *windows[i], text, full ? 1u : kProbeFunctionAlign);
            }
        }
        line.put(" scan=");
        line.put(how);
        line.put_u32(" matches=", hits[i].count);
        line.put_hex(" first-rva=", hits[i].first_rva);
        g_shell.log(CIVML_LOG_INFO, line.buf);
    }
    ProbeEdgeResult edges[kProbeEdgeCount] = {};
    probe_follow(mem, g_shell.image.base, windows, hits, edges);
    for (uint32_t i = 0; i < kProbeEdgeCount; ++i) {
        civml::Text<160> line;
        line.put(" probe edge=");
        line.put(probe_edges()[i].name);
        line.put(edges[i].read ? " target=" : " not-read");
        if (edges[i].read) {
            line.put_hex(nullptr, edges[i].target);
            line.put(probe_edges()[i].to >= 0 ? (edges[i].same ? " same=yes" : " same=no") : " (no window)");
        }
        g_shell.log(CIVML_LOG_INFO, line.buf);
    }
    civml::Text<96> done;
    done.put_u32("CIV4CEF-TEST-PROBE done elapsed-ms=", glue_tick_ms() - start_ms);
    g_shell.log(CIVML_LOG_INFO, done.buf);
}

// TEST BUILDS ONLY: the per-fill timing. The takeover calls `timing_before_fill` at the start of each draw and the after-fill hook
// below at its end; the line is logged for the first 64 completed fills and then every 16th (oracle.h, fill_timing_due).
uint32_t g_fills_timed = 0;
void timing_before_fill(void*) {
    civ4cef::minimap::glue_timer_start();
}

bool g_oracle_done = false;
void oracle_after_fill(void*, const civ4cef::minimap::FillDone& done) {
    using namespace civ4cef::minimap;
    if (fill_timing_due(++g_fills_timed)) {
        char line[160];
        format_fill_timing(g_fills_timed, done.path, done.rect.x1 - done.rect.x0, done.rect.y1 - done.rect.y0, glue_timer_us(), line,
                           sizeof line);
        g_shell.log(CIVML_LOG_INFO, line);
    }
    if (g_oracle_done) {
        return;
    }
    g_oracle_done = true;
    if (!g_shell.group_ready(FnGroup::Oracle)) {
        g_shell.log(CIVML_LOG_INFO, "oracle: not run (its windows are not verified for this build)");
        return;
    }
    const EngineMemory mem = {&glue_view, nullptr};
    const EngineWrite write = {&glue_writable, nullptr, &glue_protection};
    const FnState& call = g_shell.fn[kFnOracleFill];
    const FnState& sampler = g_shell.fn[kFnSampler];
    const FnState& builder = g_shell.fn[kFnBuilder];
    const OracleWindows windows = {{call.window, call.address, call.ready},
                                   {sampler.window, sampler.address, sampler.ready},
                                   {builder.window, builder.address, builder.ready},
                                   g_shell.globals.terrain};
    OracleAddrs addrs = {};
    const OracleFollow followed = follow_oracle(mem, windows, &addrs);
    if (followed != OracleFollow::None) {
        civml::Text<96> t;
        t.put("oracle: not run: ");
        t.put(oracle_follow_word(followed));
        g_shell.log(CIVML_LOG_WARN, t.buf);
        return;
    }
    OracleCalls calls = {};
    if (!glue_bind_oracle(nullptr, addrs, &calls)) {
        g_shell.log(CIVML_LOG_WARN, "oracle: not run: oracle-engine-not-executable");
        return;
    }
    const OracleConfig config = {16, 4096, 0};
    OracleReport report = {};
    const OracleRefusal refused = run_engine_oracle(calls, mem, write, done, config, Allocator{&glue_alloc, &glue_release, nullptr}, &report);
    if (refused != OracleRefusal::None) {
        civml::Text<96> t;
        t.put("oracle: not run: ");
        t.put(oracle_refusal_word(refused));
        g_shell.log(CIVML_LOG_WARN, t.buf);
        return;
    }
    char text[384];
    format_oracle_report(report, config.stride, text, sizeof text);
    g_shell.log(CIVML_LOG_INFO, text);
}
#endif

}  // namespace

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void) {
    return &kDescriptor;
}

CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api) {
    using namespace civ4cef::minimap;
    const EngineOps ops = {&g_create_original,
                           &g_fill_original,
                           {&ModExports::grid_size, &g_exports},
                           {&glue_view, nullptr},
                           {&glue_writable, nullptr, &glue_protection},
                           {&glue_alloc, &glue_release, nullptr},
                           {nullptr, nullptr, 0u, false},  // the maker: the engine's own create (Takeover::bind)
                           {&glue_executable, nullptr, nullptr, nullptr},
                           {&glue_bind_direct, nullptr},
#ifdef CIV4CEF_TEST_BUILD
                           &oracle_after_fill, nullptr, &timing_before_fill
#else
                           nullptr, nullptr, nullptr
#endif
    };
    // A load is one session; a second init (a test driver, never the loader) starts from clean state.
    g_shell = civ4cef::minimap::Shell();
    g_takeover = civ4cef::minimap::Takeover();
    g_exports = civ4cef::minimap::ModExports();
    g_map_rows_announced = false;
    g_takeover.bind(&g_shell, ops);
    const FnTable table = {kFns, sizeof kFns / sizeof kFns[0]};
    return g_shell.init(self, api, civml_sig_find, &table);
}

CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info) {
    CivmlStatus status = g_shell.on_phase(info);
    if (status == CIVML_OK && info != nullptr && info->phase == CIVML_PHASE_CODE_READY) {
        // The scale global is located and claimed now: data_claim is refused from a detour, and a module that cannot
        // have the word must not take a create over (it disables itself; nothing has been written).
        const civ4cef::minimap::EngineMemory mem = {&civ4cef::minimap::glue_view, nullptr};
        status = g_shell.claim_scale(mem);
    }
#ifdef CIV4CEF_TEST_BUILD
    if (status == CIVML_OK && info != nullptr && info->phase == CIVML_PHASE_CODE_READY && g_shell.code_ready && !g_shell.disabled) {
        probe_run();
    }
#endif
    if (status == CIVML_OK && info != nullptr && info->phase == CIVML_PHASE_GAMEDLL_READY && g_shell.hooks_registered &&
        !g_shell.disabled && !g_exports.resolved) {
        // The mod DLL is mapped: find the four accessors the grid size is read through (FIX-001 item 2). The
        // detours are applied already, so a takeover has nothing to read the grid with until this succeeds; if it
        // cannot, the module disables itself whole (item 8) and the stock minimap runs.
        const char* missing = "";
        if (!g_exports.resolve(self, g_shell.api, &missing)) {
            status = g_shell.disable("exports-unresolved", missing);
        } else {
            announce_map_rows();
        }
    }
    return status;
}

CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self) {
    const CivmlHostApi* api = g_shell.api;
    if (g_map_rows_announced && api->capability_withdraw != nullptr) {
        api->capability_withdraw(self, kMapRowsCapability);  // the loader also clears it on a disable; a failure here has no remedy
    }
    g_map_rows_announced = false;
    g_takeover.shutdown();
    g_shell.shutdown();
}

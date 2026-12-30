// modules/reset-trace/core/reset_trace.h
//
// Purpose: the portable core of the reset-trace test module (FIX-001 ledger row 24; gap design G3 "the optional trace",
//          moved out of the minimap test build into its own module). The module detours the entry of `NiDX9Renderer::Recreate`, the one
//          routine that calls the Direct3D 9 device's `Reset` [binary: GOG exe], through the loader's detour primitive, and logs
//          one line as each call enters and one as it returns:
//            CIV4CEF-TEST-TRACE reset n=<n> at=<enter|exit>
//          so that "a reset happened" between two captures is observed, not `[inferred]` (the harness counts the pairs).
//          The routine [binary: GOG exe, static reading of the DRM-free GOG copy]: thiscall (the renderer in `ecx`),
//          no stack argument (it returns with a plain `ret`), a bool result in `al` (the thunk passes the whole of `eax` back).
//          Three direct callers, all to its entry; none branches into the five bytes the entry jump replaces, and the loader's
//          own trampoline builder, run locally over the GOG entry, accepts it (three instructions, five bytes stolen).
//          WHERE IT IS. The window is hashed, committed as mask plus hash only (signatures/exe-gog-4a0c27e6/
//          testbuild-trace-recreate.sighash, CML-002; the `testbuild-` prefix keeps it out of every release table and the
//          minimap's own table) and compiled into this module's own table (mk/reset-trace-sigtable.mk). On a build whose table
//          holds the window (GOG) it is verified at its RVA; on any other build (Steam) the same mask and hash are matched by
//          the loader's read-only `site_verify` at every 16-aligned offset of the exe's `.text` (vendor/loader/lib/fixkit/window_scan.h, the
//          scan the automation module uses; the function entries of both builds are 16-aligned, `[inferred]` for Steam). The
//          detour is registered only when exactly one offset matched.
//          WHEN. A detour is registered in `module_init`, and an exe site verifies only from `code-ready`. The module therefore
//          declares the loader's needs bit `after-code-ready` (ABI 1.2): the loader holds it at start and starts it as soon as
//          `code-ready` is delivered (HOST-002 rule 11), whether or not a mod DLL loads, so the scan can run inside `module_init`
//          and its result can be registered in the same call. It is not an adapter and has no mod-DLL write permission.
//          Recreate is first called when the device is made or reset, later than that.
//          ITS OWN EXE PLAN. The loader applies a module's exe plan whole (SDK-001 11.8): a detour it refuses at application
//          reverts the whole module. That is why this is a module of its own: the fix (minimap) is never in its plan.
//          A missing or ambiguous window, or a refused registration, is one WARN line and no detour:
//            CIV4CEF-TEST-TRACE reset trace off reason=<window-missing|window-ambiguous|entry-outside-text|detour-refused> [status=<n>]
//          and the module stays loaded and idle.
//          `reset n=` and `testbuild-` are on tools/stagelib.py's ORACLE_NEEDLES (and `CIV4CEF-TEST-TRACE` already was), so a
//          release DLL holding this code fails `make check-no-oracle`. Compiled only when CIV4CEF_TEST_BUILD is defined. No
//          platform header, no allocation: restricted subset; tested natively.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_RESET_TRACE_CORE_RESET_TRACE_H
#define CIV4CEF_RESET_TRACE_CORE_RESET_TRACE_H

#ifdef CIV4CEF_TEST_BUILD

#include <stdint.h>

#include "vendor/loader/lib/fixkit/pe_text.h"
#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace reset_trace {

// The window's stem in the signature table (test builds only).
constexpr const char* kWindowRecreate = "testbuild-trace-recreate";

// The build whose table holds the window today; its mask and hash are what a scan of another build matches.
constexpr const char* kReferenceBuild = "gog-4a0c27e6";

// The offsets the scan asks: function entries are 16-aligned on GOG (the window's RVA is), `[inferred]` on Steam.
constexpr uint32_t kScanStride = 16;

// The field of the trace line that the release gate looks for (tools/stagelib.py ORACLE_NEEDLES).
constexpr const char* kResetField = " reset n=";

enum class Off : uint8_t { None = 0, WindowMissing, WindowAmbiguous, EntryOutsideText, DetourRefused };
const char* off_word(Off why);   // "window-missing", "window-ambiguous", "entry-outside-text", "detour-refused"

// The count of calls: `n` is the number of the call last entered (from 1), `open` the calls entered and not yet returned (a
// nested call would show as a second enter before an exit; none is expected).
struct ResetTrace {
    uint32_t n;
    uint32_t open;
};
uint32_t reset_enter(ResetTrace* t);   // counts a call in, returns its number
void     reset_exit(ResetTrace* t);    // counts a call out (never below zero)

// `CIV4CEF-TEST-TRACE reset n=<n> at=<enter|exit>`, cut at `capacity`.
void format_reset(uint32_t n, bool enter, char* out, uint32_t capacity);
// `CIV4CEF-TEST-TRACE reset trace off reason=<word>[ status=<n>]` (status only for a refused detour; for an ambiguous window
// `detail` is the count of matches and is printed as ` matches=<n>`).
void format_off(Off why, uint32_t detail, char* out, uint32_t capacity);
// `CIV4CEF-TEST-TRACE reset trace on window=testbuild-trace-recreate by=<table|scan> rva=0x<8 hex>`.
void format_on(bool by_table, uint32_t rva, char* out, uint32_t capacity);

// What the registration needs from the module (module.cpp gives the loader's `detour`, `site_verify`, `log` and the table).
struct Port {
    void* ctx;
    // The window for the running build (`*this_build` true), else the reference build's (false), else null.
    const CivmlWindow* (*window)(void* ctx, bool* this_build);
    // The loader's read-only verification of `window` at `rva` of the exe instead of its own (site_verify).
    bool (*hit)(void* ctx, const CivmlWindow& window, uint32_t rva);
    CivmlStatus (*detour)(void* ctx, const CivmlWindow* window, void* replacement, void** original_out);
    void (*log)(void* ctx, uint32_t level, const char* text);
};

// Locates Recreate (table, else scan of `text`, exactly one match, the whole window inside `text`) and registers the detour at
// it. `storage` is the module's static copy of the window (its `rva` set to the located one); the loader keeps the pointer to
// it until the exe plan is applied. True: registered (one INFO line). False: the trace is off (one WARN line, nothing
// registered or a refusal), and nothing else changes.
bool register_trace(const Port& port, const civml::TextRange& text, CivmlWindow* storage, void* replacement, void** original_out);

}  // namespace reset_trace
}  // namespace civ4cef

#endif  // CIV4CEF_TEST_BUILD

#endif  // CIV4CEF_RESET_TRACE_CORE_RESET_TRACE_H

// modules/automation/core/direct_fill.h
//
// Purpose: the two direct terrain-fill commands of the agent-automation module, `fill-light` (code 5) and `fill-rebuild`
//          (code 6): FIX-001 ledger row 15 needs a fill of the minimap base texture that does not come from the engine's
//          create (`in-create=0` in the minimap test build's fill trace), and in stock only two routines make one, neither
//          reachable from any game event, option or Python call [binary: GOG exe] (docs/minimap-engine-findings.md, "Fill
//          callers, debug entry points and the renderer side"). This module calls them, on a command AgentRepl hands over
//          (owner's decision 2026-12-14 for the direct-fill commands: the calls live here, staged through AgentRepl's existing
//          `automationStage(name)` / `automationNext()`, not in the minimap test build and not through a new hook channel;
//          CEF-005 item 10 is widened by that decision, recorded in the ADR by its docs task).
//            fill-light    the debug-menu routine "Rebuild Terrain Light": one direct full fill
//            fill-rebuild  the console command routine `ReBuildTerrain`: a terrain rebuild (a create, so a create fill),
//                          then one direct full fill
//          WHAT IS KNOWN OF THE ROUTINES [binary: GOG exe, static reading of the DRM-free GOG copy, 2026-12-14]:
//          each takes no argument and reads no register on entry (its first instruction loads the terrain-graphics global;
//          `ecx` is written before it is read); each ends in a plain return that removes nothing from the stack (the fill it
//          calls is stdcall and removes its own 24 bytes); so each is called as `void __cdecl f(void)`. The only callee
//          beyond the fill, the terrain rebuild of fill-rebuild, saves and restores the callee-saved registers. A Steam
//          caller is assumed to be the same code (the window's hash agrees, or the window is missing and nothing is called).
//          LOCATING THEM. Each routine has one hashed entry window, committed as mask plus hash only
//          (signatures/exe-gog-4a0c27e6/automation-fill-*.sighash; CML-002) and compiled into the module's own table
//          (mk/automation-sigtable.mk). On a build whose table holds the window (GOG today) it is verified at its RVA; on any
//          other build (Steam) the GOG window's mask and hash are matched by the loader's read-only `site_verify` at every
//          16-aligned offset of the exe's in-memory `.text` (both entries are 16-aligned on GOG; the FIX-001 Steam probe's
//          scan, CEF-005 item 23: no Steam dump is read). A routine is found only when exactly one offset matches.
//          WHEN THEY ARE LOCATED (live-run fix, 2026-12-14). The loader answers an exe `site_verify` only inside one of its
//          callbacks from `code-ready` on (module_init of a held module, or a phase handler); from the module's tick, where the
//          commands run, every call is CIVML_ERR_PHASE [code: civ4-mod-loader core/modhost.cpp, `enter_call` and `tick_one`].
//          The first build located lazily from the tick, so on the first Steam run every candidate was refused and the scan
//          said `matches=0` in 3 ms. So both routines are located by `locate_all`, from the module's phase handler at
//          `code-ready` (and again at a later context-C phase while one is still unknown because the loader refused), on the
//          loader's thread; a command only reads the answer. The answer, found or not, is kept for the process, and the
//          locate logs one line per routine:
//            automation: window name=<stem> located by=<table|scan> matches=<n> rva=0x<8 hex>
//            automation: window name=<stem> not-located by=<table|scan> matches=<n>[ stride=16 asked=<n>][ refused=<status>]
//            automation: window name=<stem> not-located by=none matches=0 reason=not-scanned   (a command before any locate)
//          `asked` is the number of offsets the scan asked and `refused` the loader's status that stopped it (no byte of the
//          exe is ever logged).
//          The entry it gives must lie in the exe's `.text` with the whole window (the `.text` check on the resolved entry,
//          the counterpart of the vtable checks of core/iface.h).
//          THE GUARDS, in this order, each a refusal word and no call (the word is the result of the command's line):
//            nested               a fill call is already running (the loader never nests a tick; held here anyway)
//            text-unknown         the exe's image or `.text` was not found at start
//            window-missing       the window is in no table, no offset of `.text` matches it, or it was not located (no
//                                 `code-ready` phase reached the module, or the loader refused every locate)
//            window-ambiguous     the scan matched more than one offset
//            entry-outside-text   the located entry, with its window, is not inside the exe's `.text`
//            global-outside-image the terrain-graphics global's address, read from the located window's first operand
//                                 (both windows wildcard it at +1), is not inside the exe's image
//            not-in-game          the terrain graphics are not set up: the global's object P, `TG = [P+0x8c]`, the terrain
//                                 object `T = [TG+4]` or the holder `[TG+0x18]` reads null or implausible (the same reads
//                                 the routine itself makes before it calls the fill)
//            no-create-fill       no create has run for this terrain: the holder's texture `[holder+4]` or its pixel buffer
//                                 `[[holder+4]+0x38]` (which the fill writes) reads null or implausible
//          The single-player check (`gate-kind`) and the one call per handed-over command are the channel's
//          (core/command.h). "Implausible" is below 0x10000 or not 4-byte aligned; the reads are plain loads, as the
//          routine's own: the module has no import to ask the system whether an address is mapped (its import allow-list is
//          empty, CEF-005 item 12), so a pointer the engine left dangling would fault here as it would in the routine. The
//          `no-create-fill` check is what "a create fill has run in this game" means in memory: create makes the texture and
//          its pixel buffer and stores them at the holder (`[inferred]` that nothing else does; the minimap module's own
//          direct create stores them there too).
//          No platform header, no allocation: restricted subset; tested natively with fakes.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_AUTOMATION_CORE_DIRECT_FILL_H
#define CIV4CEF_AUTOMATION_CORE_DIRECT_FILL_H

#include <stdint.h>

#include "vendor/loader/lib/fixkit/window_scan.h"
#include "modules/automation/core/iface.h"
#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace automation {

enum class FillRoutine : uint32_t { Light = 0, Rebuild = 1 };
constexpr uint32_t kFillRoutines = 2;

// The stems of the two windows (signatures/exe-*/automation-fill-*.sighash).
constexpr const char* kWindowFillLight = "automation-fill-light";
constexpr const char* kWindowFillRebuild = "automation-fill-rebuild";
const char* fill_window_name(FillRoutine which);

// The build whose table holds the windows today; its masks and hashes are what a scan of another build matches.
constexpr const char* kReferenceBuild = "gog-4a0c27e6";

// The offsets the guards use [binary: GOG exe]. The global's address is the operand of each routine's first instruction.
constexpr uint32_t kGlobalOperandOffset = 1;     // in both windows (a wildcard run of the committed mask)
constexpr uint32_t kTerrainGraphicsField = 0x8c; // P + 0x8c: the terrain-graphics object TG
constexpr uint32_t kTerrainObjectField = 0x04;   // TG + 4: the terrain heightfield object T (the fill reads its +0x50, +0x54)
constexpr uint32_t kHolderField = 0x18;          // TG + 0x18: the texture holder the fill is given
constexpr uint32_t kHolderTextureField = 0x04;   // holder + 4: the texture create made
constexpr uint32_t kTexturePixelsField = 0x38;   // texture + 0x38: the pixel buffer the fill writes
constexpr uint32_t kLowestPlausible = 0x10000;
constexpr uint32_t kScanStride = 16;

enum class FillRefusal : uint8_t {
    None = 0,
    Nested,
    TextUnknown,
    WindowMissing,
    WindowAmbiguous,
    EntryOutsideText,
    GlobalOutsideImage,
    NotInGame,
    NoCreateFill,
};
const char* fill_word(FillRefusal r);   // "called" for None, else the refusal word above

// What the module needs from the loader and the process. Every function is required.
struct FillPort {
    void* ctx;
    // The window named `name` for the running build (`*this_build` true), else the reference build's (`*this_build` false),
    // else null.
    const CivmlWindow* (*window)(void* ctx, const char* name, bool* this_build);
    // The loader's read-only verification of `window` at `rva` of the exe instead of its own (site_verify), its status as
    // answered: CIVML_OK a match, CIVML_ERR_MISMATCH a miss, anything else a refusal (vendor/loader/lib/fixkit/window_scan.h).
    CivmlStatus (*verify)(void* ctx, const CivmlWindow& window, uint32_t rva);
    // One 32-bit read of the process's memory at `address` (any alignment); false refuses it.
    bool (*read_u32)(void* ctx, uintptr_t address, uint32_t* out);
    // Calls the routine at `entry` as `void __cdecl f(void)`.
    void (*invoke)(void* ctx, uintptr_t entry);
    void (*log)(void* ctx, uint32_t level, const char* text);
};

// The scan itself is shared (vendor/loader/lib/fixkit/window_scan.h).
using ::civml::CheckedScan;

// Every `stride`-th rva of [text_rva, text_rva + text_size) at which the whole window fits (rvas that are multiples of
// `stride`; 0 is 1): asks `verify`, counts the matches, and stops at the first refusal (vendor/loader/lib/fixkit/window_scan.h,
// scan_window_checked).
CheckedScan scan_text(const FillPort& port, const CivmlWindow& window, uint32_t text_rva, uint32_t text_size, uint32_t stride);

class DirectFill {
public:
    constexpr DirectFill()
        : port_{nullptr, nullptr, nullptr, nullptr, nullptr, nullptr}, iface_(nullptr), state_{}, entry_{}, in_call_(false),
          calls_(0) {}

    // Binds the port and the exe's ranges (the held interface's image and `.text`) and forgets everything located before.
    void attach(const FillPort& port, const ExeInterface* iface) {
        *this = DirectFill();
        port_ = port;
        iface_ = iface;
    }

    // Locates each routine still unknown (by table, else by scan) and keeps the answer. Called only where the loader answers
    // `site_verify`: the module's phase handler at `code-ready` or a later context-C phase. A routine whose locate the
    // loader refused stays unknown, so a later call retries it; nothing is asked when the exe is unknown.
    void locate_all();

    // Runs the routine once if every guard passes. None: it was called and returned. Never locates: a routine not located yet
    // is `window-missing` (with one `reason=not-scanned` line).
    FillRefusal run(FillRoutine which);

    uint32_t calls() const { return calls_; }

private:
    enum class Located : uint8_t { Unknown = 0, Found, Missing, Ambiguous, OutsideText };
    void        locate(FillRoutine which);
    FillRefusal located(FillRoutine which, uintptr_t* entry);
    FillRefusal guard(uintptr_t entry) const;
    bool        read(uintptr_t address, uint32_t* out) const;
    void        log_located(FillRoutine which, const char* by, uint32_t matches, uint32_t rva, bool found, const CheckedScan* scan);

    FillPort            port_;
    const ExeInterface* iface_;
    Located             state_[kFillRoutines];
    uintptr_t           entry_[kFillRoutines];
    bool                in_call_;
    uint32_t            calls_;
};

}  // namespace automation
}  // namespace civ4cef

#endif  // CIV4CEF_AUTOMATION_CORE_DIRECT_FILL_H

// modules/minimap/core/shell.h
//
// Purpose: the lifecycle shell of the minimap module (FIX-001; CEF-001 items 2 and 4; CML-004): what the
//          module does at init and in each phase, and when it disables itself. It reaches the loader only
//          through the HostApi it is handed and finds its signature windows through an injected lookup, so
//          it includes no platform header and the native tests drive it against a fake host. The module's
//          exports (modules/minimap/module.cpp) are the thin layer that hands it the real ones.
// Authors: Matt Modene (@mattmodene)
//
// What the shell does, and does not do yet:
//   - module_init: checks the HostApi it was given is the whole v1.0 table, reads its options, reads the
//     build label. It reaches the engine in no way: no site is verified, nothing is read or written there.
//   - A phase before code-ready: nothing. Code is decrypted only at run time (FIX-001 Context), so no
//     engine contact is possible or attempted; the shell records that a later phase arrived early and
//     makes no HostApi call.
//   - code-ready: a read-only pre-flight of the two engine sites the fix will hook (the create and the
//     fill function of the whole-map texture), by their hashed windows, for the build the loader reports.
//     All-or-nothing for those two (the mandatory core): if the build is unknown, a window is missing or a
//     window does not verify, the module disables itself with one logged reason (vendor/loader/lib/fixkit/disable.h) and the
//     stock minimap runs. The optional groups (the direct create's six windows, the test build's oracle's three)
//     are verified in the same pass and never disable the module: a gate, a missing window or a mismatch makes
//     that group not ready, with one WARN, and the module takes its fallback (FnGroup).
//   - d3d-ready (after code-ready): recorded and logged. The device capabilities are read here by the
//     shell of the draw task, for the size policy (size_policy.h).
//   - Every other phase: nothing. The shutdown phase is the loader's; the module has nothing to release.
//   - claim_scale (called by the module once code-ready has passed): locates the two engine globals and claims the
//     four bytes of the scale global with the loader's `data_claim`, the one word of an image the module writes. Both
//     are part of the mandatory core: a global that cannot be located, or a claim the loader refuses (another module
//     holds the bytes, or any other status), disables the module with one logged reason.
//   - read_inputs (called once per fill by the draw task's detour, not by any phase): finds the terrain-graphics
//     and scale globals from the operands the published fill window masks, in the bytes of the window the
//     loader matched at code-ready, and reads the height bytes, the terrain geometry and the sun vectors
//     through an injected view of the engine's memory (engine_inputs.h). A refusal is one distinct reason, one
//     ERROR line, and a `false` return the caller answers with the stock behaviour; nothing is half-written.
//   - Given a hook table (the module's two replacement functions and the cells the loader writes the engine's own
//     functions into), `init` also applies the per-build gate (build_gates.h) and, when the build passes it,
//     registers the two detours through the loader's `detour` primitive, create first and then fill: the loader
//     verifies each window at code-ready, claims the bytes, applies both or neither and reverts them in reverse
//     order on shutdown or self-disable (HOOK-001 items 2 and 7). A build that fails the gate, a missing window
//     or a refused registration disables the module whole, with one logged reason, before any detour is placed.
//     The shell contains no hooking code and writes no memory; the replacements are the module's (takeover.h).
//   - The gate table has a slot for each of: create, fill, direct create, oracle (build_gates.h). The mandatory slots decide
//     the module; the other two decide only whether their optional group is tried.

#ifndef CIV4CEF_MINIMAP_SHELL_H
#define CIV4CEF_MINIMAP_SHELL_H

#include <stdint.h>

#include "modules/minimap/core/build_gates.h"
#include "modules/minimap/core/engine_inputs.h"
#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace minimap {

// The module's identifier: its descriptor name and the section of its configuration (CEF-001 item 4).
constexpr const char* kModuleName = "minimap";

// The names of the two engine sites in the signature table (the stems of signatures/exe-*/minimap-*.sighash).
constexpr const char* kWindowCreate = "minimap-create";
constexpr const char* kWindowFill = "minimap-fill";
// The six optional windows of the direct create (FnGroup::DirectCreate): the create's tail, the texture wrap, the pixel-buffer
// constructor, the texture factory, the texture-manager getter and the object kind-of test.
constexpr const char* kWindowCreateTail = "minimap-create-tail";
constexpr const char* kWindowWrap = "minimap-texture-wrap";
constexpr const char* kWindowCtor = "pixel-buffer-ctor";
constexpr const char* kWindowFactory = "texture-from-pixels";
constexpr const char* kWindowManager = "texture-manager-get";
constexpr const char* kWindowKindOf = "object-kind-of";

// The module's options: the keys of its own section, with their documented defaults (modules/minimap/README.md).
struct Config {
    bool divider;           // `divider`: draw the faint row-band divider when a map script declares a band (FIX-001 item 1)
    bool allow_unconfirmed;  // `allow-unconfirmed-build`: enable a build the gate table enables only by this setting
};
constexpr Config kDefaultConfig = {true, false};

// Reads `text` as the exact lower-case `true` or `false` (the loader's own boolean form, HOST-004 item 4).
// Returns false, leaving `*out` unchanged, for anything else.
bool parse_bool(const char* text, bool* out);

// The window of build `build_label` named `name`, or null (vendor/loader/lib/sigtable/sigtable.h civml_sig_find).
using WindowLookupFn = const CivmlWindow* (*)(const char* build_label, const char* name);

// Room for the exe build label the loader reports (a label is a few characters, as `gog-4a0c27e6`), terminator
// included. The shell keeps a copy: civml_sdk.h does not state how long the `exe_build_label` pointer of
// CivmlHostInfo stays valid, so nothing here depends on it past the call that returned it (review finding F4).
constexpr uint32_t kBuildLabelCapacity = 64;

// The engine functions the module acts on, as one table (the shell holds no other list of them). Each entry names
// a window of the signature table, the group it belongs to, its gate and, for a detour, the replacement and the cell
// the loader writes the engine's own function into (the SDK's `original_out`: static storage valid for the process).
//   Mandatory    the fill and create detours: all-or-nothing (FIX-001 items 8 and 12). A missing
//                window, a refused registration or a window that does not verify disables the module whole. An entry
//                with a `replacement` is registered with the loader's `detour` primitive; one without is only verified
//                (the loader's `site_verify`) and its address kept.
//   DirectCreate optional, a group: the functions the direct create calls (the module calls them itself, never detours
//                them), verified and kept. The group is all or none: when one entry's gate is unmet, its window is
//                absent or it does not verify, the whole group is not ready, one WARN line says so once, and the module
//                takes the fallback route (the scale route). It never disables the module.
//   Oracle       optional and test builds only (oracle.h): a group of its own with the same rule; a release build's table
//                holds none.
enum class FnGroup : uint32_t { Mandatory = 0, DirectCreate, Oracle };

constexpr uint32_t kMaxFns = 12;
constexpr uint32_t kFnCreate = 0;  // the mandatory entries' places in a table
constexpr uint32_t kFnFill = 1;
constexpr uint32_t kFnCreateTail = 2;  // the DirectCreate entries' places (the module's table, modules/minimap/module.cpp)
constexpr uint32_t kFnWrap = 3;
constexpr uint32_t kFnCtor = 4;
constexpr uint32_t kFnFactory = 5;
constexpr uint32_t kFnManager = 6;
constexpr uint32_t kFnKindOf = 7;
constexpr uint32_t kFnOracleFill = 8;  // the Oracle entries' places, in a test build's table
constexpr uint32_t kFnSampler = 9;
constexpr uint32_t kFnBuilder = 10;

struct EngineFn {
    const char* window;       // the window's name in the signature table
    FnGroup     group;
    uint32_t    gate;         // the BuildGate::fn index its calling convention is gated by, or kNoGate (build_gates.h)
    void*       replacement;  // non-null: a detour (mandatory entries only)
    void**      original;     // where the loader writes the engine's own function (a detour only)
};

struct FnTable {
    const EngineFn*  fns;
    uint32_t         count;  // at most kMaxFns; the mandatory entries come first
    const BuildGate* gates = nullptr;  // the gate table to judge by; null: the recorded one (a test passes its own)
    uint32_t         gate_count = 0;
};

// What the shell learned about one entry at code-ready.
struct FnState {
    const CivmlWindow* window;   // the window (static table data), null until looked up
    uint32_t           address;  // the entry's first byte in the exe, 0 until ready
    bool               ready;
    bool               warned;   // an optional entry's absence was logged
};

// The state of one loaded module. Constant-initialised (no constructor runs: the DLL has no start-up code);
// `init` is the only thing that fills it.
struct Shell {
    CivmlModule*        self = nullptr;
    const CivmlHostApi* api = nullptr;
    WindowLookupFn      lookup = nullptr;
    Config              config = kDefaultConfig;
    char                build_label[kBuildLabelCapacity] = {};  // copy of the loader's label; empty: none, or too long to be one
    bool                inited = false;
    bool                disabled = false;     // set when the module asked the loader to disable it, or was shut down
    bool                code_ready = false;   // the pre-flight passed
    bool                d3d_ready = false;
    bool                d3d_early = false;    // d3d-ready arrived before code-ready
    const EngineFn*     fns = nullptr;          // the module's function table (static storage), from init
    uint32_t            fn_count = 0;
    FnState             fn[kMaxFns] = {};       // what code-ready found, entry by entry
    ImageRange          image = {0u, 0u};       // the exe's image, from host_info
    Globals             globals = {0u, 0u};     // found by the first read_inputs, from the window's operands
    bool                globals_located = false;
    bool                scale_claimed = false;   // the loader granted the claim on the scale global
    bool                refusal_logged = false;  // read_inputs logged `logged_refusal` and no fill has succeeded since
    InputRefusal        logged_refusal = InputRefusal::None;
    bool                hooks_registered = false;  // the mandatory detours were registered at init
    const BuildGate*    gates = nullptr;        // the gate table in force (from init)
    uint32_t            gate_count = 0;
    bool                group_warned[3] = {};   // a group's absence was logged: DirectCreate, Oracle (Mandatory's is never set)

    // `table` null: the lifecycle only (no gate, no detour; the two mandatory windows are verified at code-ready).
    // Otherwise the mandatory gates are applied and, when they pass, the mandatory detours are registered (see above).
    CivmlStatus init(CivmlModule* handle, const CivmlHostApi* host, WindowLookupFn find_window,
                     const FnTable* table = nullptr);
    CivmlStatus on_phase(const CivmlPhaseInfo* info);
    void        shutdown();

    // Reads one fill's inputs. True: `*out` holds them all. False: refused (one ERROR line says why, unless the
    // module is disabled or was never initialised, which logs nothing) and `*out` is as it was; the caller runs
    // the stock path. Reads only; places no hook.
    bool        read_inputs(const EngineMemory& mem, EngineInputs* out);

    // Finds the two engine globals from the verified fill window (once; the answer is kept). None: they are
    // known (`globals`). Anything else is the reason, and nothing is logged here.
    InputRefusal locate(const EngineMemory& mem);

    // Locates the globals and claims the scale global (once), after code-ready has passed; nothing when the module
    // is disabled or code-ready has not passed. A refusal disables the module (see above).
    CivmlStatus claim_scale(const EngineMemory& mem);

    // True when the optional group has at least one entry and every one of them is ready (code-ready verified it).
    bool        group_ready(FnGroup group) const;

    // Writes one line to the loader's log; nothing when the module was never initialised.
    void        log(uint32_t level, const char* text) const;

    // Asks the loader to disable the module, once, with one logged reason (the all-or-nothing of CML-004).
    // Returns the status the entry point should return (CIVML_OK once the request was taken).
    CivmlStatus disable(const char* reason, const char* detail);

private:
    CivmlStatus register_hooks();
    CivmlStatus no_window(const char* name);
    void        note_optional_absent(uint32_t i, const char* why);
    bool        group_failed(FnGroup group) const;
    CivmlStatus preflight(const CivmlPhaseInfo* info);
    void        read_options();
    bool        read_bool_option(const char* key, bool* out);
    void        note_d3d_ready();
};

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_MINIMAP_SHELL_H

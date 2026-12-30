// modules/minimap/core/build_gates.h
//
// Purpose: the per-build gate of the minimap module (FIX-001 Recommended Design, opening paragraph, and Spike S4;
//          CML-004; HOOK-002 on what an unknown build means) as one recorded table and one pure function. The
//          module takes over two engine functions, create and fill, and a fill takeover without a create takeover
//          is not a supported state (item 8, all-or-nothing). So each build records, for each function, whether
//          the gate `unverified-calling-convention` is lifted (its calling convention has been read from that
//          build's exe, or run in game on it), and the module enables only on a build where BOTH are lifted.
//          Nothing else in the module decides which build may run: a change of a gate is a change of this table
//          and of the tests that read it, never of a code path.
//          Portable: no platform header, no library call, no state.
// Authors: Matt Modene (@mattmodene)
//
// The recorded state (docs/minimap-engine-findings.md, "Calling convention"; FIX-001 Recommended Design and items 11 to 13):
//   steam-53869b61  create: lifted (stdcall, two stack arguments, in game: Spike S4 and S12 ran the typed
//                   replacements on this build).  fill: lifted (stdcall, six stack arguments, the same runs).
//                   Enabled by default: the Steam field-offset verdict of 2026-12-01 is "plausible" (the values
//                   read pass every structural check and our image equalled the stock image to within one unit in
//                   a byte over 10,027,008 bytes), so `explicit_setting` is false. See modules/minimap/README.md.
//                   direct and oracle: lifted (2026-12-01, after the Steam probe run: all nine windows of the two groups
//                   matched exactly once in a whole-.text scan of this build with the GOG masks and hashes, and the seven
//                   call edges that have a window on the far side landed on the matching windows; the four edges with no
//                   window are ruled in FIX-001 item 12: the fill is the verified fill, the allocation
//                   routine is corroborated by the loader's committed window and checked for agreement of its two call sites and for executable memory at run time, the array delete is the oracle's
//                   alone and a test build's). The conventions are the ones read from the GOG exe: the windows are the same
//                   bytes, so the call sites carry the same argument set-up and callee-pop. Each optional group is still
//                   all or none per build, and a miss is the scale route, never a disable.
//   gog-4a0c27e6    create: lifted (stdcall, two stack arguments, read from the GOG exe 2026-12-01: the callee-pop
//                   return of 8, `ecx` overwritten before it is read, both callers push two words).  fill:
//                   lifted (six stdcall stack arguments, read from the GOG exe).  direct: lifted (the engine
//                   routines a direct create calls, each convention read from the GOG exe: allocation cdecl,
//                   pixel-buffer constructor thiscall, texture factory fastcall-shaped, kind-of thiscall).
//                   oracle: lifted (sampler stdcall, cache builder `edi` register convention, array delete cdecl).
//   any other build, or none: not in the table; the module never places a detour.

#ifndef CIV4CEF_MINIMAP_BUILD_GATES_H
#define CIV4CEF_MINIMAP_BUILD_GATES_H

#include <stdint.h>

namespace civ4cef {
namespace minimap {

// The state of the gate `unverified-calling-convention` for one function on one build. An entry nobody wrote
// down is unverified (the zero value), never lifted.
enum class Gate : uint32_t {
    UnverifiedCallingConvention = 0,  // it is not verified: the function must not be taken over or called
    Lifted                            // the convention is verified on this build: the function may be used
};

// The functions a build record holds a gate for, by index (the shell's function table names the index of each
// of its entries). Create and fill are the two the module takes over; the other slots are for functions it only
// calls, each added with its own record and test.
constexpr uint32_t kGateCreate = 0;
constexpr uint32_t kGateFill = 1;
constexpr uint32_t kGateDirect = 2;  // the functions a direct create calls (the optional DirectCreate group)
constexpr uint32_t kGateOracle = 3;  // the functions the test-build oracle calls (the optional Oracle group)
constexpr uint32_t kGateFns = 4;
// An entry that names no gate: a function the module only locates (its bytes are read, never called), so no calling
// convention is in question.
constexpr uint32_t kNoGate = 0xFFFFFFFFu;

// One build's record.
struct BuildGate {
    const char* label;             // the loader's exe_build_label
    Gate        fn[kGateFns];      // one per function index; the unused ones stay unverified
    bool        explicit_setting;  // true: enabled only when the player sets `allow-unconfirmed-build=true`
};

// Why a build does or does not enable the module.
enum class GateOutcome : uint32_t {
    Enabled = 0,
    UnknownBuild,       // no label, or a label the table does not hold
    GateUnmet,          // a function's gate is not lifted on this build
    NeedsExplicitSetting  // both gates are lifted, but the build is enabled only by an explicit setting
};

struct GateVerdict {
    GateOutcome outcome;
    const char* word;    // the log word of the outcome: `enabled`, `unknown-build`, `gate-unmet`, `explicit-setting`
    const char* detail;  // for GateUnmet, which function and gate (`create unverified-calling-convention`); else null
};

// The recorded table, in one place.
const BuildGate* recorded_gates(uint32_t* count);

// The verdict for `label` against `table`, judging the first `n_fns` gates in index order (the mandatory
// functions of the module; the detail names the function and the gate, for example
// `create unverified-calling-convention`). `allow_unconfirmed` is the player's explicit setting. A null or empty
// label, or a label not in the table, is UnknownBuild; otherwise the first unmet gate is named. Pure.
GateVerdict evaluate_gates(const BuildGate* table, uint32_t count, const char* label, bool allow_unconfirmed,
                           uint32_t n_fns);

// The same for the two functions the module takes over (create, then fill). Pure.
GateVerdict evaluate_gates(const BuildGate* table, uint32_t count, const char* label, bool allow_unconfirmed);

// The state of gate `index` on `label`: unverified for a label not in the table or an index out of range. This is
// how an optional function (one the module only calls) asks whether its convention is verified on this build.
Gate gate_of(const BuildGate* table, uint32_t count, const char* label, uint32_t index);

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_MINIMAP_BUILD_GATES_H

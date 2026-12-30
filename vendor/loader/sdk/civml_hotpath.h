/* sdk/civml_hotpath.h
 *
 * Purpose: the hot-path detour pattern of HOOK-005, as inline code a module includes: the state of one
 *          hooked function (the original, two counters), the pieces of a replacement that decides cheaply
 *          and passes everything else through (pre-check), of one that calls the original first and adjusts
 *          its answer (post-adjust), and the sanctioned call of a verified non-exported function. Header
 *          only, plain C, no platform header, no allocation, no logging, no lock, no I/O: a replacement
 *          written with these pieces cannot do any of those on the hot path through the helpers.
 *          Adds nothing to the module ABI (civml_sdk.h is unchanged): it uses the HostApi as it is.
 * Authors: Matt Modene (@mattmodene)
 *
 * THE RULES (HOOK-005 items 1 to 5; the engine-side rules are the module's own, EXT-002 item 7).
 *
 *   1. Pre-check with pass-through. The replacement tests its own case first, with the cheapest test it has,
 *      and hands everything else to the original: one compare, one indirect call.
 *
 *          static CivmlHotSite g_site;                       // static: the loader writes `original` later
 *          int CIVML_THISCALL replace(void* self, int a) {
 *              return CIVML_HOT_PRECHECK(&g_site, is_my_case(self, a), my_answer(self, a),
 *                                        CIVML_HOT_ORIGINAL(&g_site, int (CIVML_THISCALL *)(void*, int))(self, a));
 *          }
 *          // at module_init:   api->detour(self, &site, (void*)replace, civml_hot_original_slot(&g_site));
 *
 *   2. Post-adjust. For a function whose result the engine caches, call the original FIRST and adjust the
 *      result after it, so the engine's cache only ever holds the unadjusted value. Whether the cache really
 *      fills only through that function is the module author's test to write; the loader cannot check it.
 *
 *          int CIVML_THISCALL replace(void* self, int a) {
 *              return CIVML_HOT_POST_ADJUST(&g_site, adjust(self, a, CIVML_HOT_ORIGINAL(...)(self, a)));
 *          }
 *
 *   3. The verified call. A module may call a non-exported function of the mod DLL at the address that
 *      `site_verify` returned for its hashed window (SDK-001 item 11.10; HOOK-005 item 3), with the thiscall
 *      helper, in context C on the game thread, and never without it: no verified window, no call.
 *      CivmlHotCallee holds that address; civml_hot_callee_address() is null until civml_hot_callee_verify()
 *      has succeeded, so a call site tests it and does nothing otherwise. No STL type crosses this boundary
 *      (the mod DLL's allocator is not ours).
 *
 *   4. No heap, no log, no lock on the hot path. One exception: a replacement that is about to answer from a
 *      table may first call `map_state` (civml_sdk.h) to learn of lost map events, which takes the loader's short
 *      lock. It does so only when a record decides, never on the common path, and the module's budget test covers
 *      that case. Nothing here allocates, logs or locks. The two counters are read at shutdown (or from outside
 *      the hot path); they are plain integers, written by the game thread only, and a reader on another thread may
 *      see a stale value, never a torn one on i686. State the replacement reads is a static table the module fills
 *      elsewhere (CML-006).
 *
 *   5. A per-call budget test. tests/native/hotbudget.h (the loader's test kit, not shipped) runs a
 *      replacement over a synthetic input a fixed number of times and fails when the mean cost of the
 *      pass-through case exceeds the stated ceiling (the loader's default is CIVML_HOT_DEFAULT_BUDGET_NS).
 *      Each hot-path module has one such test.
 *
 * The macros are macros, not functions, because the call to the original has the signature of the hooked
 * function, which no plain-C helper can state generally; each argument is evaluated once, in the order
 * written. Under C++ the same macros are used unchanged.
 *
 * Calling convention of the replacement and of the original: civml_thiscall.h.
 */
#ifndef CIVML_SDK_HOTPATH_H
#define CIVML_SDK_HOTPATH_H

#include <stddef.h>
#include <stdint.h>

#include "sdk/civml_sdk.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Every helper is `static inline`; a module that includes the header and uses a subset must not trip
 * -Wunused-function (clang warns about an unused static inline function of the main file). */
#if defined(__GNUC__) || defined(__clang__)
#  define CIVML_HOT_FN static inline __attribute__((unused))
#else
#  define CIVML_HOT_FN static inline
#endif

/* The loader's default budget, in nanoseconds per call, for the pass-through case measured by the native
 * test kit (an ASan and UBSan build on a development machine). A module states its own number; this is a
 * starting point (HOOK-005 item 5), not a promise about the game on a player's machine. */
#define CIVML_HOT_DEFAULT_BUDGET_NS 200u

/* One hooked function. Module-owned, STATIC storage (the loader writes `original` after civml_hot_original_slot's
 * address was handed to detour, possibly after the call returned). Zero-initialised is its valid initial state. */
typedef struct CivmlHotSite {
    void*    original; /* the trampoline to the original function; null until the loader has armed the detour */
    uint32_t own;      /* calls the replacement answered itself (pre-check) or adjusted (post-adjust) */
    uint32_t passed;   /* calls handed to the original unchanged */
} CivmlHotSite;

/* The address to give `detour` as `original_out`. */
CIVML_HOT_FN void** civml_hot_original_slot(CivmlHotSite* site) { return &site->original; }

/* The original, or null before the detour is armed. A replacement can only run once armed, so a null here is a
 * wiring defect; the caller treats it as "do nothing" if it can and never calls through it. */
CIVML_HOT_FN void* civml_hot_original(const CivmlHotSite* site) { return site->original; }

CIVML_HOT_FN void civml_hot_note_own(CivmlHotSite* site) { site->own += 1u; }
CIVML_HOT_FN void civml_hot_note_passed(CivmlHotSite* site) { site->passed += 1u; }

/* The original as a typed function pointer: CIVML_HOT_ORIGINAL(&site, int (CIVML_THISCALL *)(void*, int)). */
#define CIVML_HOT_ORIGINAL(site, fn_type) ((fn_type)civml_hot_original(site))

/* Pre-check with pass-through: `own_case` decides; true gives `own_result`, false gives `pass_call` (the call of the
 * original). Both results have the same type. Exactly one of them is evaluated. */
#define CIVML_HOT_PRECHECK(site, own_case, own_result, pass_call) \
    ((own_case) ? (civml_hot_note_own(site), (own_result)) : (civml_hot_note_passed(site), (pass_call)))

/* Post-adjust: `adjusted` is an expression that calls the original and adjusts its result (the original call is
 * evaluated first, as an argument of the adjusting function). Counts the call as own and yields the adjusted value. */
#define CIVML_HOT_POST_ADJUST(site, adjusted) (civml_hot_note_own(site), (adjusted))

/* ---- the sanctioned call of a verified function (rule 3) ---- */

typedef struct CivmlHotCallee {
    void* address; /* null until verified */
} CivmlHotCallee;

/* Verifies `site` through the host (`site_verify`: the hashed window at the site must match) and records the
 * address it returned. Returns 1 on success. Returns 0 and leaves the address null for a null argument, a HostApi
 * too small to carry `site_verify` (an older loader), any status but CIVML_OK, and a null address: nothing is
 * callable then, and the module stays inert or asks to be disabled, as its own rules say. Context B or C
 * (site_verify's own rule: an exe site is CIVML_ERR_PHASE before `code-ready`). */
CIVML_HOT_FN int civml_hot_callee_verify(CivmlHotCallee* callee, const CivmlHostApi* api, CivmlModule* self,
                                          const CivmlSite* site) {
    void* address = 0;
    if (callee == 0) return 0;
    callee->address = 0;
    if (api == 0 || site == 0) return 0;
    if (api->struct_size < offsetof(CivmlHostApi, site_verify) + sizeof(api->site_verify)) return 0;
    if (api->site_verify == 0) return 0;
    if (api->site_verify(self, site, &address) != CIVML_OK) return 0;
    if (address == 0) return 0;
    callee->address = address;
    return 1;
}

/* The verified address, or null: call through it only when it is not null. */
CIVML_HOT_FN void* civml_hot_callee_address(const CivmlHotCallee* callee) { return callee->address; }

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* CIVML_SDK_HOTPATH_H */

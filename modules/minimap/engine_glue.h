// modules/minimap/engine_glue.h
//
// Purpose: the platform half of the minimap module: the four operations the portable core is given that need the
//          operating system (CEF-001; the core's seam, modules/minimap/core/). A view of engine memory that
//          vouches for a range with a page query before the core reads or writes it (the module's replacement
//          functions run on the game's own thread, outside the loader's fault fence, so an unmapped address
//          must be refused, not touched), and the cache's block, taken from and returned to the system's page
//          allocator. The system calls are the three the loader's import allow-list holds for this purpose:
//          VirtualQuery, VirtualAlloc and VirtualFree. The definitions are in engine_glue.cpp, the only file of
//          the module that includes a platform header; the native tests supply their own.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_MINIMAP_ENGINE_GLUE_H
#define CIV4CEF_MINIMAP_ENGINE_GLUE_H

#include <stddef.h>
#include <stdint.h>

#include "modules/minimap/core/direct_create.h"
#ifdef CIV4CEF_TEST_BUILD
#include "modules/minimap/core/oracle_engine.h"
#endif

namespace civ4cef {
namespace minimap {

// A pointer to `length` bytes at the 32-bit engine address `address` that are committed, readable and not a
// guard page, or null. The bytes stay valid for the duration of one rebuild.
const void* glue_view(void* context, uint32_t address, uint32_t length);

// As glue_view, and the whole range is writable.
void* glue_writable(void* context, uint32_t address, uint32_t length);

// As glue_view, and every page of the range is committed and executable (a verified function's address must be
// code, not data, before a pointer is made from it).
bool glue_executable(void* context, uint32_t address, uint32_t length);

// The page protection the system reports at `address` (its own number), 0 when the page is not committed. Read only to
// say, in the log, why a write was refused.
uint32_t glue_protection(void* context, uint32_t address);

// `bytes` of committed read-write memory, page aligned, or null; and its return (`bytes` is the size it was
// taken with).
void* glue_alloc(void* context, size_t bytes);
void  glue_release(void* context, void* block, size_t bytes);

// Binds the direct create's typed engine calls (direct_create.h) to the addresses `follow_direct` read from the verified
// windows: the allocation routine (cdecl), the pixel-buffer constructor (thiscall), the texture-manager getter (cdecl), the
// texture factory (fastcall-shaped), the kind-of test (thiscall) and a vtable-slot-zero destroy, each address first checked to
// be in committed executable pages. False (and `*out` untouched) when any is not. The state is static (one module, one set
// of addresses); a second bind replaces it.
bool glue_bind_direct(void* context, const DirectAddrs& addrs, DirectCalls* out);

#ifdef CIV4CEF_TEST_BUILD
// TEST BUILDS ONLY: binds the oracle's three engine routines (oracle_engine.h): the stdcall sampler, the cache builder (edi = T,
// through the register shim, vendor/loader/lib/fixkit/regcall.h) and the cdecl array delete, each address first checked executable.
bool glue_bind_oracle(void* context, const OracleAddrs& addrs, OracleCalls* out);

// TEST BUILDS ONLY: a millisecond tick (the system's GetTickCount, on the loader's import allow-list), for the Steam probe's
// progress and elapsed-time lines. Differences only: it wraps every 49 days.
uint32_t glue_tick_ms();

// TEST BUILDS ONLY: a stopwatch on the system's QueryPerformanceCounter and QueryPerformanceFrequency (both on the loader's import
// allow-list), for the per-fill timing line. `glue_timer_start` notes the counter; `glue_timer_us` is the microseconds since,
// saturating at 2^32-1 (71 minutes), 0 when the system has no counter. One timer: the fill runs on one thread, never nested.
void     glue_timer_start();
uint32_t glue_timer_us();
#endif

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_MINIMAP_ENGINE_GLUE_H

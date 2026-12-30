// modules/minimap/core/oracle_engine.h
//
// Purpose: the engine side of the test-build-only oracle (oracle.h): follows the three oracle windows to the engine's
//          terrain sampler, its normal-cache builder and the array delete the builder's cache is freed with, and runs
//          the cache-builder sequence around a strided walk of the sampler (FIX-001 Recommended Design part 6). The
//          engine is reached only through OracleCalls, so the native tests drive it with a fake. TEST BUILDS ONLY:
//          absent from a release (check-no-oracle). Every offset below is an operand of a published, hashed window
//          (signatures/exe-gog-4a0c27e6/testbuild-oracle-*.sighash), read from the live bytes of the verified window,
//          never an address of its own; the targets must equal the verified whole-function windows.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_MINIMAP_ORACLE_ENGINE_H
#define CIV4CEF_MINIMAP_ORACLE_ENGINE_H

#ifdef CIV4CEF_TEST_BUILD

#include <stdint.h>

#include "modules/minimap/core/direct_create.h"
#include "modules/minimap/core/lightmap_cache.h"
#include "modules/minimap/core/oracle.h"
#include "modules/minimap/core/takeover.h"

namespace civ4cef {
namespace minimap {

constexpr uint32_t kOracleBuilderCall = 0x23;   // the call's rel32, in the fill-sampler-call window
constexpr uint32_t kOracleGlobalA = 0x11;       // the terrain-graphics global, twice in that window
constexpr uint32_t kOracleGlobalB = 0xdc;
constexpr uint32_t kOracleSamplerCall = 0x10c;  // the sampler call's rel32
constexpr uint32_t kOracleBuilderDelete = 0x26; // the builder's first array-delete call, in the builder's own window

struct OracleWindows {
    WindowRef call;      // the fill's shade branch
    WindowRef sampler;   // the sampler, whole
    WindowRef builder;   // the cache builder, whole
    uint32_t  terrain_global;  // the fill window's terrain-graphics global
};

struct OracleAddrs {
    uint32_t sampler, builder, deleter;
};

enum class OracleFollow : uint32_t { None = 0, NotReady, Unreadable, NotMasked, TargetMismatch, GlobalMismatch };
const char* oracle_follow_word(OracleFollow r);

OracleFollow follow_oracle(const EngineMemory& mem, const OracleWindows& w, OracleAddrs* out);

// The engine's functions, typed (the glue makes the real calls; a test fakes them). All take T, the terrain object.
struct OracleCalls {
    void* context;
    bool (*build)(void* context, uint32_t terrain);                                          // the cache builder (edi = T)
    bool (*sample)(void* context, uint32_t terrain, const float pos[3], float normal[3]);    // stdcall(T, pos, out, water = 0)
    bool (*release)(void* context, uint32_t block);                                          // the array delete
};

enum class OracleRefusal : uint32_t { None = 0, NoImage, CacheBusy, TooLarge, BuildFailed, CacheNotBuilt, NotWritable, NoReadAccess, NoMemory };
const char* oracle_refusal_word(OracleRefusal r);

constexpr uint32_t kOracleCacheBound = 256u * 1024u * 1024u;  // the temporary cache's estimate may not exceed this

// The sequence: [T+0x5c] is 0 -> estimate within the bound -> build -> [T+0x5c] not 0 -> strided walk of the sampler
// against the drawn image -> release the block -> [T+0x5c] = 0. The report is filled only when None is returned.
//
// `alloc` gives the module's own side its lightmap workspace (workspace_bytes(a), taken once and returned before the call
// ends): "ours" is the module's own per-sample normal (texel_normal, lightmap.h) from the same height bytes, never a copy of
// the engine's. The report also carries the height bytes' range (height_min, height_max). NoMemory when no workspace.
OracleRefusal run_engine_oracle(const OracleCalls& calls, const EngineMemory& mem, const EngineWrite& write, const FillDone& done,
                                const OracleConfig& config, const Allocator& alloc, OracleReport* report);

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_TEST_BUILD

#endif  // CIV4CEF_MINIMAP_ORACLE_ENGINE_H

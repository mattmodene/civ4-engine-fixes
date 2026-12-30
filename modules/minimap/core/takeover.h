// modules/minimap/core/takeover.h
//
// Purpose: what the minimap module does when the engine calls its two texture functions (FIX-001 Decision items
//          4 and 5 and 8; Recommended Design parts 4, 5 and 7) as a portable unit. The module's two replacement
//          functions (modules/minimap/module.cpp) are one-line thunks into `Takeover::on_create` and
//          `Takeover::on_fill`; everything the replacements do is here, against an injected set of engine
//          operations, so the native tests drive it with a fake engine and the unit includes no platform header,
//          holds no hooking code and calls nothing but what it is given.
// Authors: Matt Modene (@mattmodene)
//
// create (docs/minimap-engine-findings.md, "The create function"): stdcall(holder, shade).
//   - A grid whose scaled size fits the stock texture (both dimensions at most 2048 at the engine's own scale)
//     passes straight through to the engine's own create, and the engine's own scale is put back first if an
//     earlier, larger grid had lowered it: small maps keep stock fidelity (item 4).
//   - A larger grid takes over: the size policy plans the texture (item 5), and the makers are tried in order
//     (FIX-001 items 11 to 13). (1) The DIRECT create, where its optional window group is ready and every
//     operand was followed and cross-checked (direct_create.h; GOG): the module writes the planned scale, then makes the
//     pixel buffer and the texture itself with the engine's own routines (up to 4096 a side, never a block-sampled plan),
//     swaps it into the holder and runs its own fill. A refusal says one word (`create direct refused: <word>`), releases
//     what it made and falls to (2) the SCALE route: the chosen whole scale is written to the scale global BEFORE the
//     engine's create runs (so create, fill, the shade-mask builder and the texture-matrix function all read it, item 4
//     last bullet), and the engine's own create allocates the texture through the engine's own pixel-buffer routine at
//     that scale and calls the fill. That route's budget is the stock 2048 per axis with power-of-two sizes (the
//     engine's own rounding); a plan it cannot make takes (3) the stock path with the engine's scale put back and one
//     log line. The takeover's log line ends `route=direct` or `route=scale`.
//   - Any failure BEFORE the scale is written (the grid size or the scale global cannot be read, the scale is
//     not a whole number, the write is refused) takes the stock path: nothing was changed (item 8).
// fill: stdcall(holder, x0, x1, y0, y1, shade).
//   - With no takeover active it passes through to the engine's own fill.
//   - With a takeover active it draws our lightmap from the engine's inputs into the engine's own pixel buffer
//     (pixel_buffer.h: only a buffer that is exactly the planned one), honouring the rectangle, bumps the buffer's
//     revision once at the end, and drops the stock heartbeat call. The stock fill is never its fallback: any
//     failure (inputs refused, buffer not the planned one, no memory) leaves the buffer as create made it, logs
//     it, and the minimap is blank-safe for that rebuild. A set shade flag is drawn without shadow and logged
//     once.
// Threads: the engine calls both on its main thread; `shutdown` runs at the loader's safe point. A rebuild in
// progress at shutdown is counted (`busy`) and the scale is then left as it is, not put back mid-rebuild.

#ifndef CIV4CEF_MINIMAP_TAKEOVER_H
#define CIV4CEF_MINIMAP_TAKEOVER_H

#include <stddef.h>
#include <stdint.h>

#include "vendor/loader/lib/fixkit/engine_call.h"
#include "modules/minimap/core/direct_create.h"
#include "modules/minimap/core/engine_inputs.h"
#include "modules/minimap/core/lightmap_cache.h"
#include "modules/minimap/core/pixel_buffer.h"
#include "modules/minimap/core/shell.h"
#include "modules/minimap/core/size_policy.h"

// The engine's two texture functions are stdcall on i686 (CIVML_STDCALL, vendor/loader/lib/fixkit/engine_call.h).

namespace civ4cef {
namespace minimap {

using CreateFn = civml::StdcallFn<void, void*, uint32_t>;                                        // (holder, shade)
using FillFn = civml::StdcallFn<void, void*, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t>;  // (holder, x0, x1, y0, y1, shade)

// The scale global's 32 bits, read as a whole number of texels per plot. The engine's type for it is not
// recorded; both a small integer and a whole-valued single are accepted, in their own encoding, and anything
// else is Unknown (the module then takes the stock path and says so).
enum class ScaleKind : uint32_t { Unknown = 0, Integer, Float };
struct ScaleValue {
    ScaleKind kind;
    uint32_t  value;  // texels per plot, 1 to 1024; 0 when Unknown
};
ScaleValue scale_classify(uint32_t bits);
// The 32 bits of the whole number `k` (1 to 1024) in `kind`'s encoding; 0 for Unknown or a k out of range.
uint32_t scale_encode(ScaleKind kind, uint32_t k);

// The texel rectangle a fill rectangle (x0, x1, y0, y1, in the terrain's vertex units, the image being a by b of
// them) covers in an image of sw by sh texels: each edge scaled by sw / a or sh / b, the near edges rounded
// down and the far edges rounded up (so at least every texel the engine's own fill would write), clamped to the
// image. A rectangle with x0 >= x1 or y0 >= y1 is empty, and so is one over the arithmetic's bound: a or b above
// 65536, or sw or sh above 16384 (a product is then at most 2^30, so the 32-bit arithmetic cannot wrap). Pure.
Rect texel_rect(uint32_t x0, uint32_t x1, uint32_t y0, uint32_t y1, uint32_t a, uint32_t b, uint32_t sw, uint32_t sh);

// The grid size the engine's own create reads (the mod DLL's exported accessors, FIX-001 item 2).
struct GridSource {
    bool (*size)(void* context, uint32_t* width, uint32_t* height);  // true: both are 1 or more
    void* context;
};

// The operation that makes the texture of a takeover (FIX-001 Recommended Design part 4): the strategy of a create is
// (1) plan the texture, (2) write the scale (the fill, the shade-mask builder and the texture-matrix function read
// it whatever makes the texture), (3) make the texture through this operation, (4) run the fill path. The default
// maker is the engine's own create, which allocates the texture at the written scale and calls the fill itself
// (`fills` true), within the stock 2048 per side; a maker that creates the texture directly sets `fills` false (the
// module then draws the whole image itself, after the maker returns) and its own `max_side`.
struct TextureMaker {
    // Makes the texture of `plan` for the create of `holder`. True: made, and `*fill_holder` is the holder the fill
    // path reads the texture from (a maker that ran the engine's create, whose own call into the fill already
    // drew, leaves it null). False: nothing was made and the create falls back, scale put back, to the engine's.
    bool (*make)(void* context, void* holder, uint32_t shade, const SizePlan& plan, void** fill_holder);
    void*    context;
    uint32_t max_side;  // the largest texture side it can make; 0 means the stock 2048
    bool     fills;     // its own call runs the fill (the engine's create does); false: the module runs it
};

// The state a completed fill leaves, for the test build's diagnostics (the oracle); pointers valid during the call only.
struct FillDone {
    const EngineInputs* inputs;
    const ImageView*    image;   // the drawn image: texel (0, 0), the row stride, the bytes per texel
    const SizePlan*     plan;
    uint32_t            holder;
    const char*         path;    // how the cache answered: rendered, partial or copied
    Rect                rect;    // the texels this fill covered
};

// The direct create's binding to the engine (direct_create.h): given the addresses the module followed from the verified
// windows, the glue makes the typed calls (each checked executable) and returns false when it cannot. The core never makes
// a pointer from an address.
struct DirectOps {
    bool (*bind)(void* context, const DirectAddrs& addrs, DirectCalls* out);
    void* context;
};

// The largest side a direct create makes: the 64 MiB ceiling of the size policy allows 4096 square. This is a fixed figure
// of ours, NOT the device's: the device's real maximum texture size is never read here, and some Direct3D 9 hardware
// reports less (2048 exists, [inferred]). On a device limited to 2048 the factory may refuse a larger texture (null, which
// becomes the refusal `texture-create-failed` and the scale route) or the refusal may only show when the texture is drawn,
// where nothing here handles it. Owner decision of 2026-12-01: keep 4096, and read the device's limit later (backlog work).
// FIX-001 item 5, "Plans it makes".
constexpr uint32_t kDirectTextureMax = 4096;

// Everything the takeover needs from outside. All of it is injected; none of it is a platform call here.
struct EngineOps {
    void**       create_original;  // where the loader writes the engine's own create (the detour's original_out)
    void**       fill_original;    //   and fill
    GridSource   grid;
    EngineMemory mem;              // reads
    EngineWrite  write;            // writes of the engine's heap objects (the pixels, the revision); the scale global,
                                   // the one word in an image, is written through the HostApi's data_write instead
    Allocator    alloc;            // the cache's memory
    TextureMaker maker;            // null `make`: the engine's own create (set by `bind`)
    civml::EngineCalls calls;            // typed calls into the engine, for a maker or sampler that calls it directly
    DirectOps    direct;           // the direct create's binding to the engine; null `bind`: none in this module
    void (*after_fill)(void* context, const FillDone& done);  // test builds only: after a completed fill; null in a release build
    void*  after_fill_context;
    void (*before_fill)(void* context);  // test builds only: at the start of each draw (the timing's start); null in a release build
};

// How a write of the scale global through the loader's data_write ended, each a distinct log word.
enum class ScaleSwap : uint32_t { Done = 0, NoGlobals, NotWritable, Changed, Refused };

enum class DirectState : uint32_t { Unchecked = 0, Unbound, Bound };

struct Takeover {
    Shell*    shell = nullptr;
    EngineOps ops = {};

    // The scale global, remembered: the engine's own value (`stock_bits`, known once seen before any write of
    // ours) and what we last wrote (`written_bits`).
    bool     stock_known = false;
    uint32_t stock_bits = 0;
    bool     written = false;
    uint32_t written_bits = 0;
    bool     shut = false;           // shutdown began: every later call passes through to the engine
    bool     protection_logged = false;

    // The takeover in force: set by a create that took over, cleared by a create that passed through.
    bool     plan_active = false;
    SizePlan plan = {};
    uint32_t grid_w = 0;
    uint32_t grid_h = 0;

    DirectState   direct_state = DirectState::Unchecked;  // decided once, at the first takeover (direct_usable)
    DirectCalls   direct_calls = {};
    const char*   direct_word = "direct";                 // the word of the last direct refusal
    LightmapCache cache = {};
    int32_t       busy = 0;               // rebuilds in progress (create or fill), for the shutdown's scale put-back
    const char*   last_failure = nullptr;  // the word of the last logged failure, until a success clears it
    const char*   last_direct_failure = nullptr;  // the last direct refusal word logged, until a direct create succeeds
    bool          shade_logged = false;
    uint32_t      logged_ok = 0;
    bool          fill_cap_told = false;  // the one line saying the fill log is capped has been written
    uint32_t      creates_tried = 0;      // take-over attempts, for the `n=` of the create line

    // Counters, for tests and the log (never read by the logic).
    uint32_t creates_passed = 0;   // creates that went to the engine unchanged
    uint32_t creates_taken = 0;    // creates that took over
    uint32_t fills_passed = 0;
    uint32_t fills_drawn = 0;      // fills completed by our drawing (the revision was bumped)
    uint32_t fills_refused = 0;    // fills that left the buffer alone

    // Binds the shell and the engine operations; empties the cache around the injected allocator.
    void bind(Shell* s, const EngineOps& o);

    void on_create(void* holder, uint32_t shade);
    void on_fill(void* holder, uint32_t x0, uint32_t x1, uint32_t y0, uint32_t y1, uint32_t shade);

    // Puts the engine's own scale back (when it is still ours and no rebuild is running), releases the cache's
    // memory and ends any takeover. Called once, from module_shutdown.
    //
    // `shutdown` first shuts the takeover (`shut`): from then on `usable()` is false and a create or fill that
    // still arrives (the loader reverts the detours after module_shutdown, so one can) passes to the engine and
    // writes nothing. When a rebuild is in progress the scale and the cache are left as they are, and the cache's
    // block is released only by the process's end.
    void shutdown();

private:
    bool usable() const;
    bool draw(void* holder, uint32_t x0, uint32_t x1, uint32_t y0, uint32_t y1, uint32_t shade);
    static bool engine_create_maker(void* context, void* holder, uint32_t shade, const SizePlan& plan, void** fill_holder);
    static bool direct_maker(void* context, void* holder, uint32_t shade, const SizePlan& plan, void** fill_holder);
    static bool maker_caps(void* context, DeviceCaps* out);
    bool direct_usable();
    enum class Attempt : uint32_t { Made, NoPlan, Failed, Stop };
    Attempt attempt(const TextureMaker& maker, bool last, bool is_direct, void* holder, uint32_t shade, uint32_t gw,
                    uint32_t gh, const ScaleValue& stock);
    void pass_create(void* holder, uint32_t shade);
    void pass_fill(void* holder, uint32_t x0, uint32_t x1, uint32_t y0, uint32_t y1, uint32_t shade);
    ScaleSwap swap_scale(uint32_t expected, uint32_t value);
    void fail(const char* stage, const char* word);
    void drawn_ok(const char* path, const Rect& r);
};

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_MINIMAP_TAKEOVER_H

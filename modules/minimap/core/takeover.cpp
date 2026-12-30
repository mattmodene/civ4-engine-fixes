// modules/minimap/core/takeover.cpp
//
// Purpose: implementation of takeover.h. Restricted subset: no library call, no allocation (the cache's memory
//          is the injected allocator's), no global constructor, no platform header, no hooking code.
// Authors: Matt Modene (@mattmodene)

#include "modules/minimap/core/takeover.h"

#include "vendor/loader/lib/fixkit/text.h"
#include "modules/minimap/core/size_policy.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace minimap {

namespace {

constexpr uint32_t kMaxScale = 1024;
constexpr uint32_t kLoggedDrawsMax = 4;  // successful fills written to the log: the first few only

// Counts a rebuild in and out, so a shutdown can tell that one is running.
struct BusyScope {
    int32_t* counter;
    explicit BusyScope(int32_t* c) : counter(c) { __atomic_add_fetch(counter, 1, __ATOMIC_SEQ_CST); }
    ~BusyScope() { __atomic_sub_fetch(counter, 1, __ATOMIC_SEQ_CST); }
    BusyScope(const BusyScope&) = delete;
    BusyScope& operator=(const BusyScope&) = delete;
};

const char* status_word(FillStatus s) {
    switch (s) {
        case FillStatus::Rendered: return "rendered";
        case FillStatus::Partial: return "partial";
        case FillStatus::Copied: return "copied";
        case FillStatus::BadInputs: return "cache-bad-inputs";
        case FillStatus::BadHeights: return "cache-bad-heights";
        case FillStatus::BadImage: return "cache-bad-image";
        case FillStatus::OutOfMemory: return "out-of-memory";
        case FillStatus::BadAllocator: return "bad-allocator";
    }
    return "unknown";
}

}  // namespace

ScaleValue scale_classify(uint32_t bits) {
    ScaleValue v = {ScaleKind::Unknown, 0};
    if (bits >= 1 && bits <= kMaxScale) {
        v.kind = ScaleKind::Integer;  // a single below 2^-126 is never a scale, so the two encodings do not overlap
        v.value = bits;
        return v;
    }
    const uint32_t sign = bits >> 31;
    const int32_t  exp = static_cast<int32_t>((bits >> 23) & 0xFFu) - 127;
    if (sign != 0 || exp < 0 || exp > 10) {
        return v;  // negative, below 1, or 2048 and above (or not finite)
    }
    const uint32_t mant = (bits & 0x7FFFFFu) | 0x800000u;
    const uint32_t shift = static_cast<uint32_t>(23 - exp);
    if ((mant & ((1u << shift) - 1u)) != 0) {
        return v;  // not a whole number
    }
    const uint32_t k = mant >> shift;
    if (k < 1 || k > kMaxScale) {
        return v;
    }
    v.kind = ScaleKind::Float;
    v.value = k;
    return v;
}

uint32_t scale_encode(ScaleKind kind, uint32_t k) {
    if (k < 1 || k > kMaxScale) {
        return 0;
    }
    if (kind == ScaleKind::Integer) {
        return k;
    }
    if (kind != ScaleKind::Float) {
        return 0;
    }
    uint32_t e = 0;
    while ((k >> (e + 1)) != 0) {
        ++e;
    }
    return ((e + 127u) << 23) | ((k << (23 - e)) & 0x7FFFFFu);
}

Rect texel_rect(uint32_t x0, uint32_t x1, uint32_t y0, uint32_t y1, uint32_t a, uint32_t b, uint32_t sw, uint32_t sh) {
    Rect r = {0, 0, 0, 0};
    if (a == 0 || b == 0 || sw == 0 || sh == 0 || x0 >= x1 || y0 >= y1) {
        return r;
    }
    const uint32_t cx0 = x0 < a ? x0 : a;
    const uint32_t cx1 = x1 < a ? x1 : a;
    const uint32_t cy0 = y0 < b ? y0 : b;
    const uint32_t cy1 = y1 < b ? y1 : b;
    // 32-bit arithmetic, smaller than a 64-bit divide (which would call the builtins archive's ___udivdi3). A
    // grid side is at most 2^16 (a grid is at most 65535, kMaxInput) and an image side at most 2^14, so a product
    // is at most 2^30 and `cx1 * sw + a - 1` stays below 2^32: nothing wraps at the bound.
    if (a > (1u << 16) || b > (1u << 16) || sw > (1u << 14) || sh > (1u << 14)) {
        return r;
    }
    r.x0 = cx0 * sw / a;
    r.x1 = (cx1 * sw + a - 1) / a;
    r.y0 = cy0 * sh / b;
    r.y1 = (cy1 * sh + b - 1) / b;
    if (r.x1 > sw) {
        r.x1 = sw;
    }
    if (r.y1 > sh) {
        r.y1 = sh;
    }
    if (r.x0 > r.x1) {
        r.x0 = r.x1;
    }
    if (r.y0 > r.y1) {
        r.y0 = r.y1;
    }
    return r;
}

void Takeover::bind(Shell* s, const EngineOps& o) {
    *this = Takeover{};
    shell = s;
    ops = o;
    if (ops.maker.make == nullptr) {
        ops.maker = {&Takeover::engine_create_maker, this, kStockTextureMax, true};
    }
    cache_init(&cache, o.alloc);
}

bool Takeover::usable() const {
    return !shut && shell != nullptr && shell->inited && !shell->disabled && shell->code_ready && ops.grid.size != nullptr &&
           ops.create_original != nullptr && ops.fill_original != nullptr;
}

// Writes one line for a failure, once for each distinct word until a draw succeeds again (a rebuild that fails
// every time is one line, not one a rebuild).
void Takeover::fail(const char* stage, const char* word) {
    if (same_text(last_failure, word)) {  // by content: two equal words from two units are one word
        return;
    }
    last_failure = word;
    LogText line;
    line.put(stage);
    line.put(" refused: ");
    line.put(word);
    shell->log(CIVML_LOG_ERROR, line.c_str());
}

// One write of the scale global through the loader (data_write, a compare-and-swap on the address the shell claimed
// at code-ready): it changes only if it still holds what this rebuild read. Each way it can end is told apart, so the
// log names the stage that failed (a page the loader will not write is not a scale that someone else changed).
ScaleSwap Takeover::swap_scale(uint32_t expected, uint32_t value) {
    if (!shell->globals_located) {
        return ScaleSwap::NoGlobals;
    }
    const CivmlStatus status = shell->api->data_write(
        shell->self, reinterpret_cast<void*>(static_cast<uintptr_t>(shell->globals.scale)), &expected, &value, sizeof value);
    if (status == CIVML_OK) {
        return ScaleSwap::Done;
    }
    if (status == CIVML_ERR_MISMATCH) {
        return ScaleSwap::Changed;
    }
    if (status != CIVML_ERR_NOT_PERMITTED) {
        return ScaleSwap::Refused;
    }
    if (!protection_logged && ops.write.protection != nullptr) {
        protection_logged = true;  // once: the page's protection says why the loader would not write it
        LogText line;
        line.put_u32("scale global page protection=", ops.write.protection(ops.write.context, shell->globals.scale));
        line.put(" (the system's number); not writable");
        shell->log(CIVML_LOG_WARN, line.c_str());
    }
    return ScaleSwap::NotWritable;
}

static const char* swap_word(ScaleSwap s) {
    switch (s) {
        case ScaleSwap::Done: return "scale-written";
        case ScaleSwap::NoGlobals: return "scale-no-globals";
        case ScaleSwap::NotWritable: return "scale-not-writable";
        case ScaleSwap::Changed: return "scale-changed-under-us";
        case ScaleSwap::Refused: return "scale-write-refused";
    }
    return "scale-write";
}

void Takeover::pass_create(void* holder, uint32_t shade) {
    // The engine's own create at the engine's own scale: put the scale back first if a larger grid lowered it.
    if (written && stock_known) {
        uint32_t now = 0;
        if (read_engine_word(ops.mem, shell->globals.scale, &now) && now == written_bits) {
            const ScaleSwap back = swap_scale(written_bits, stock_bits);
            if (back == ScaleSwap::Done) {
                written = false;
            } else {
                fail("create", swap_word(back));
            }
        } else {
            written = false;  // someone else changed it (or it cannot be read): it is no longer ours to put back
        }
    }
    plan_active = false;
    ++creates_passed;
    void* f = *ops.create_original;
    if (f != nullptr) {
        reinterpret_cast<CreateFn>(f)(holder, shade);
    }
}

void Takeover::pass_fill(void* holder, uint32_t x0, uint32_t x1, uint32_t y0, uint32_t y1, uint32_t shade) {
    ++fills_passed;
    void* f = *ops.fill_original;
    if (f != nullptr) {
        reinterpret_cast<FillFn>(f)(holder, x0, x1, y0, y1, shade);
    }
}

bool Takeover::engine_create_maker(void* context, void* holder, uint32_t shade, const SizePlan&, void**) {
    Takeover* self = static_cast<Takeover*>(context);
    void*     f = *self->ops.create_original;
    if (f == nullptr) {
        return true;  // nothing to call (a test that never set it): the takeover state stands, as it always did
    }
    reinterpret_cast<CreateFn>(f)(holder, shade);
    return true;
}

// The caps a maker with a side limit above the stock 2048 gives the size policy as the device's.
bool Takeover::maker_caps(void* context, DeviceCaps* out) {
    const uint32_t side = *static_cast<const uint32_t*>(context);
    out->max_texture_width = side;
    out->max_texture_height = side;
    out->non_pow2 = 0;  // power-of-two sizes, as the engine's own create rounds
    return true;
}

// The direct maker: the engine's own routines, called by the module (direct_create.h). A refusal is one word, kept for
// the log; the create then falls back to the scale route.
bool Takeover::direct_maker(void* context, void* holder, uint32_t, const SizePlan& plan, void** fill_holder) {
    Takeover*           self = static_cast<Takeover*>(context);
    const DirectRefusal r = direct_make(self->direct_calls, self->ops.mem, self->ops.write,
                                        static_cast<uint32_t>(reinterpret_cast<uintptr_t>(holder)), plan);
    if (r != DirectRefusal::None) {
        self->direct_word = direct_refusal_word(r);
        return false;
    }
    *fill_holder = holder;
    return true;
}

// Whether the direct create can be used on this build, decided once: its windows verified (the shell's optional group), every
// operand followed and cross-checked, and the typed calls bound by the glue. Any miss is one WARN with its word and the scale
// route is used; nothing is retried.
bool Takeover::direct_usable() {
    if (direct_state != DirectState::Unchecked) {
        return direct_state == DirectState::Bound;
    }
    direct_state = DirectState::Unbound;
    if (ops.direct.bind == nullptr || !shell->group_ready(FnGroup::DirectCreate)) {
        return false;  // no direct create in this module, or the shell already said why its windows are not ready
    }
    DirectWindows w = {};
    const FnState* f = shell->fn;
    w.tail = {f[kFnCreateTail].window, f[kFnCreateTail].address, f[kFnCreateTail].ready};
    w.wrap = {f[kFnWrap].window, f[kFnWrap].address, f[kFnWrap].ready};
    w.ctor = {f[kFnCtor].window, f[kFnCtor].address, f[kFnCtor].ready};
    w.factory = {f[kFnFactory].window, f[kFnFactory].address, f[kFnFactory].ready};
    w.manager = {f[kFnManager].window, f[kFnManager].address, f[kFnManager].ready};
    w.kind_of = {f[kFnKindOf].window, f[kFnKindOf].address, f[kFnKindOf].ready};
    w.fill_address = f[kFnFill].address;
    w.terrain_global = shell->globals.terrain;
    DirectAddrs         addrs = {};
    const FollowRefusal r = follow_direct(ops.mem, shell->image, w, &addrs);
    const char*         why = follow_refusal_word(r);
    if (r == FollowRefusal::None && !ops.direct.bind(ops.direct.context, addrs, &direct_calls)) {
        why = "bind-failed";
    } else if (r == FollowRefusal::None) {
        direct_state = DirectState::Bound;
        shell->log(CIVML_LOG_INFO, "direct create bound: every window verified and every operand followed");
        return true;
    }
    LogText line;
    line.put("direct-unbound reason=");
    line.put(why);
    line.put("; the scale route is used");
    shell->log(CIVML_LOG_WARN, line.c_str());
    return false;
}

// One attempt at the takeover with `maker`: plan within its limit, write the scale, make the texture, and run the fill if the
// maker did not. Nothing is logged for a plan the maker cannot make (the caller tries the next maker, and says it only
// when the last one fails), and `Stop` means the scale write was refused and the stock path is to run.
Takeover::Attempt Takeover::attempt(const TextureMaker& maker, bool last, bool is_direct, void* holder, uint32_t shade, uint32_t gw,
                          uint32_t gh, const ScaleValue& stock) {
    // The size limit is the maker's, not a constant here: the engine's own create makes at most 2048 a side, and
    // the device is then "unread" as before; a maker with a larger limit gives it as the device's caps.
    const uint32_t   limit = maker.max_side != 0 ? maker.max_side : kStockTextureMax;
    const DeviceView unread = {nullptr, nullptr};
    const DeviceView limited = {&Takeover::maker_caps, const_cast<uint32_t*>(&limit)};
    SizePlan         p = {};
    if (!plan_texture(gw, gh, stock.value, limit == kStockTextureMax ? unread : limited, &p) || p.block != 1 ||
        p.tex_w > limit || p.tex_h > limit) {
        if (last) {
            fail("create", "beyond-stock-create");  // only block sampling could draw it: this maker cannot
        }
        return Attempt::NoPlan;
    }
    const uint32_t chosen = scale_encode(stock.kind, p.scale);
    if (chosen == 0) {
        fail("create", "scale-encode");
        return Attempt::Stop;
    }
    const uint32_t held = written ? written_bits : stock_bits;  // what the scale global holds now
    if (chosen != held) {
        const ScaleSwap swapped = swap_scale(held, chosen);
        if (swapped != ScaleSwap::Done) {
            fail("create", swap_word(swapped));
            return Attempt::Stop;
        }
        written = true;  // set only when a write happened: it means "the global holds our value"
        written_bits = chosen;
    }
    // The scale global holds the chosen scale now, before the texture is made (and so before the fill, the
    // shade-mask builder and the texture-matrix function read it).
    plan = p;
    grid_w = gw;
    grid_h = gh;
    plan_active = true;
    last_failure = nullptr;
    LogText line;
    line.put("create takes over grid=");
    line.put_u32(nullptr, gw);
    line.put_u32("x", gh);
    line.put_u32(" scale=", p.scale);
    line.put_u32(" engine-scale=", stock.value);
    line.put_u32(" texture=", p.tex_w);
    line.put_u32("x", p.tex_h);
    line.put(is_direct ? " route=direct" : " route=scale");
    line.put_u32(" n=", ++creates_tried);
    shell->log(CIVML_LOG_INFO, line.c_str());
    void* fill_holder = nullptr;
    if (!maker.make(maker.context, holder, shade, p, &fill_holder)) {
        plan_active = false;
        // A direct refusal that repeats on every rebuild (a device that never takes the plan) is told once per reason: the
        // scale route's success between two of them clears `last_failure`, so the direct word has a memory of its own.
        if (!is_direct) {
            fail("create", "texture-not-made");
        } else if (!same_text(last_direct_failure, direct_word)) {
            last_direct_failure = direct_word;
            fail("create direct", direct_word);
        }
        return Attempt::Failed;
    }
    if (is_direct) {
        last_direct_failure = nullptr;
    }
    ++creates_taken;
    if (!maker.fills) {
        // A texture made without the engine's create: nothing has called the fill, so the module runs the fill path
        // itself, over the whole image (a rectangle past the grid is clamped to it), or the image stays blank.
        if (fill_holder == nullptr || !draw(fill_holder, 0, 0xFFFFFFFFu, 0, 0xFFFFFFFFu, shade)) {
            fail("create", "fill-after-create");
        }
    }
    return Attempt::Made;
}

void Takeover::on_create(void* holder, uint32_t shade) {
    const BusyScope scope(&busy);
    if (!usable()) {
        ++creates_passed;
        void* f = ops.create_original != nullptr ? *ops.create_original : nullptr;
        if (f != nullptr) {
            reinterpret_cast<CreateFn>(f)(holder, shade);
        }
        return;
    }
    uint32_t gw = 0, gh = 0;
    if (!ops.grid.size(ops.grid.context, &gw, &gh) || gw < 1 || gh < 1 || gw > kMaxInput || gh > kMaxInput) {
        fail("create", "grid-size");
        pass_create(holder, shade);
        return;
    }
    const InputRefusal located = shell->locate(ops.mem);
    uint32_t           bits = 0;
    if (located != InputRefusal::None) {
        fail("create", input_refusal_word(located));
        pass_create(holder, shade);
        return;
    }
    if (!read_engine_word(ops.mem, shell->globals.scale, &bits)) {
        fail("create", "scale-unreadable");
        pass_create(holder, shade);
        return;
    }
    if (!written || bits != written_bits) {
        // Nothing of ours is in it: this is the engine's own value. That includes a value someone else wrote over
        // ours (an option change, a reload), which is the engine's now and what a later put-back must restore.
        stock_known = true;
        stock_bits = bits;
        written = false;
    }
    const ScaleValue stock = scale_classify(stock_bits);
    if (stock.kind == ScaleKind::Unknown) {
        fail("create", "scale-type-unknown");
        pass_create(holder, shade);
        return;
    }
    if (fits_stock(gw, gh, stock.value)) {
        pass_create(holder, shade);  // item 4: a grid that fits runs the stock path, at the engine's own scale
        return;
    }
    // The makers in order: the direct create where it is bound, then the module's maker (the engine's own create unless
    // one is set), then the engine's own create at its own scale. A maker that cannot plan or refuses hands over to the next.
    const bool         direct = direct_usable();
    const TextureMaker direct_make_entry = {&Takeover::direct_maker, this, kDirectTextureMax, false};
    const TextureMaker chain[2] = {direct_make_entry, ops.maker};
    for (uint32_t i = direct ? 0u : 1u; i < 2u; ++i) {
        const Takeover::Attempt a = attempt(chain[i], i == 1u, i == 0u, holder, shade, gw, gh, stock);
        if (a == Attempt::Made) {
            return;
        }
        if (a == Attempt::Stop) {
            break;
        }
    }
    pass_create(holder, shade);  // puts the scale back and runs the engine's own create
}

void Takeover::drawn_ok(const char* path, const Rect& r) {
    last_failure = nullptr;
    if (logged_ok >= kLoggedDrawsMax) {
        if (!fill_cap_told) {
            fill_cap_told = true;
            // The count is the constant itself, so the text cannot drift from the cap it describes.
            LogText cap;
            cap.put_u32("fill log: first ", kLoggedDrawsMax);
            cap.put(" fills logged, the rest silent");
            shell->log(CIVML_LOG_INFO, cap.c_str());
        }
        return;
    }
    ++logged_ok;
    LogText line;
    line.put("fill drawn path=");
    line.put(path);
    line.put_u32(" image=", plan.image_w);
    line.put_u32("x", plan.image_h);
    line.put_u32(" rect=", r.x0);
    line.put_u32(",", r.y0);
    line.put_u32("-", r.x1);
    line.put_u32(",", r.y1);
    shell->log(CIVML_LOG_INFO, line.c_str());
}

void Takeover::on_fill(void* holder, uint32_t x0, uint32_t x1, uint32_t y0, uint32_t y1, uint32_t shade) {
    const BusyScope scope(&busy);
    if (!usable() || !plan_active) {
        pass_fill(holder, x0, x1, y0, y1, shade);
        return;
    }
    draw(holder, x0, x1, y0, y1, shade);
}

// Draws our lightmap into the texture `holder` names for the rectangle given (the whole of a fill, whoever calls it).
// True when a fill completed; false leaves the buffer as it was and says why (the shell or `fail` logged it).
bool Takeover::draw(void* holder, uint32_t x0, uint32_t x1, uint32_t y0, uint32_t y1, uint32_t shade) {
    if ((shade & 0xFFu) != 0u && !shade_logged) {
        shade_logged = true;  // no stock caller sets it; its mask path is dormant, so we draw with no shadow
        shell->log(CIVML_LOG_WARN, "fill: the shade flag is set; drawing without shadow (the stock fill is not a fallback)");
    }
    if (ops.before_fill != nullptr) {  // test builds only
        ops.before_fill(ops.after_fill_context);
    }
    EngineInputs in = {};
    if (!shell->read_inputs(ops.mem, &in)) {
        ++fills_refused;  // the shell logged the reason
        return false;
    }
    if (scale_classify(in.scale_bits).value != plan.scale) {
        ++fills_refused;
        fail("fill", "scale-changed");  // the scale global is not what this takeover wrote
        return false;
    }
    const BufferPlan bp = {plan.tex_w, plan.tex_h, plan.image_w, plan.image_h};
    PixelBuffer      pb = {};
    const BufferRefusal br =
        read_pixel_buffer(ops.mem, ops.write, static_cast<uint32_t>(reinterpret_cast<uintptr_t>(holder)), bp, &pb);
    if (br != BufferRefusal::None) {
        ++fills_refused;
        fail("fill", buffer_refusal_word(br));
        return false;
    }
    const ImageView dest = {pb.pixels, static_cast<size_t>(pb.width) * pb.bpp, pb.bpp, pb.bytes};
    const Rect      r = texel_rect(x0, x1, y0, y1, in.geometry.a, in.geometry.b, plan.image_w, plan.image_h);
    const FillStatus st =
        cache_fill_rect(&cache, in.geometry, in.light, in.heights, plan.image_w, plan.image_h, dest, r);
    if (st != FillStatus::Rendered && st != FillStatus::Partial && st != FillStatus::Copied) {
        ++fills_refused;
        fail("fill", status_word(st));
        return false;
    }
    bump_revision(pb);  // once, at the end of a completed fill
    ++fills_drawn;
    drawn_ok(status_word(st), r);
    if (ops.after_fill != nullptr) {  // test builds only (module.cpp sets it): a release build leaves it null
        const FillDone done = {&in, &dest, &plan, static_cast<uint32_t>(reinterpret_cast<uintptr_t>(holder)), status_word(st), r};
        ops.after_fill(ops.after_fill_context, done);
    }
    return true;
}

void Takeover::shutdown() {
    if (shell == nullptr) {
        return;
    }
    shut = true;  // first: a call that arrives from here on passes through to the engine
    if (__atomic_load_n(&busy, __ATOMIC_SEQ_CST) != 0) {
        shell->log(CIVML_LOG_WARN, "shutdown while a rebuild is running: the scale global and the cache are left as they are");
        return;
    }
    if (written && stock_known) {
        uint32_t now = 0;
        if (read_engine_word(ops.mem, shell->globals.scale, &now) && now == written_bits) {
            const ScaleSwap back = swap_scale(written_bits, stock_bits);
            if (back == ScaleSwap::Done) {
                shell->log(CIVML_LOG_INFO, "shutdown: the engine's own scale is back");
            } else {
                LogText line;
                line.put("shutdown: the scale is left lowered: ");
                line.put(swap_word(back));
                shell->log(CIVML_LOG_WARN, line.c_str());
            }
        }
    }
    written = false;
    plan_active = false;
    cache_shutdown(&cache);
}

}  // namespace minimap
}  // namespace civ4cef

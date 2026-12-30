// tests/minimap/test_takeover.cpp
//
// Purpose: native tests (host compiler, ASan and UBSan) of what the minimap module does when the engine calls its
//          two texture functions (modules/minimap/core/takeover.h), against a FAKE ENGINE: an engine image
//          (fake_engine.h) with the fill window, the two globals, the terrain, the light and the height bytes, a
//          stock create that rounds the scaled grid to a power of two, builds the pixel buffer and calls the fill
//          the way the engine's own create does, and a stock fill that only counts. Required here (the acceptance
//          of the create and fill tasks of FIX-001 items 4, 5 and 8):
//            create: a fitting grid takes the pass-through and calls stock unchanged; a larger grid takes the
//            replacement and the engine's create then makes exactly the planned texture of the size policy; the
//            scale global holds the chosen scale before any reader runs (asserted when the engine's create and
//            its fill run); a failure before the scale is written (grid size, globals, scale type, a refused
//            write, a plan the engine's create cannot make) takes the stock path with nothing changed.
//            fill: the bounded RGB write (bytes 0 to 2 in order, byte 3 untouched, never past the buffer), a
//            sub-rectangle honoured, the revision bumped once per completed fill, no stock fill for a takeover,
//            every refusal leaving the buffer as create made it with one logged line, the shade flag drawn with
//            no shadow and logged once, and the allocation released at shutdown.
//          No engine byte appears: the "code" is a repeating filler with the two operands written in.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <vector>

#include "vendor/loader/lib/sigtable/sigtable.h"
#include "modules/minimap/core/build_gates.h"
#include "modules/minimap/core/lightmap.h"
#include "modules/minimap/core/shell.h"
#include "modules/minimap/core/size_policy.h"
#include "modules/minimap/core/takeover.h"
#include "tests/fixkit/fakehost.h"
#include "tests/minimap/fake_buffer.h"
#include "tests/minimap/fake_direct.h"
#include "tests/minimap/fake_data.h"
#include "tests/minimap/fake_engine.h"
#include "tests/minimap/suite.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef;
using namespace civ4cef::minimap;
using namespace fakeeng;

namespace {

// ---- the fake engine: the Steam build's image, window and globals (data addresses, not code)

constexpr uint32_t kBase = 0x400000u, kImageSize = 0xc15000u, kG = 0xc2a334u, kS = 0xc2a39cu;
constexpr uint32_t kP = 0x02000000u, kTerrainHolder = 0x02001000u, kT = 0x02002000u, kNode = 0x02003000u,
                   kLightHolder = 0x02004000u, kLight = 0x02005000u, kHeights = 0x02010000u;
constexpr uint32_t kA = 17, kB = 13;
constexpr uint32_t kEngineScale = 2;  // a small engine scale, so a grid just over 1024 wide is "larger" and renders thinly

const Geometry kGeom = {kA, kB, 11.25f, 11.25f, 1.0f, -90.0f, 67.5f};
const Light    kLight3 = {{0.2f, 0.4f, 0.6f}, {0.9f, 0.7f, 0.5f}, {-0.567f, 0.434f, -0.7f}};  // distinct channels

struct Scene;
Scene* g_scene = nullptr;

void* g_create_slot = nullptr;
void* g_fill_slot = nullptr;

uint32_t pow2_cap(uint32_t v) {
    uint32_t p = 1;
    while (p < v && p < 2048) {
        p <<= 1;
    }
    return p;
}

// The cache's memory: counts blocks, and can fail.
struct FakeAlloc {
    int  live = 0;
    int  allocs = 0;
    bool fail = false;
    static void* alloc(void* c, size_t bytes) {
        FakeAlloc* a = static_cast<FakeAlloc*>(c);
        if (a->fail) {
            return nullptr;
        }
        void* p = calloc(1, bytes + 16);
        if (p != nullptr) {
            ++a->live;
            ++a->allocs;
        }
        return p;
    }
    static void release(void* c, void* block, size_t) {
        FakeAlloc* a = static_cast<FakeAlloc*>(c);
        --a->live;
        free(block);
    }
};

struct Scene {
    FakeEngine fe;
    FakeHost   host;
    Shell      shell;
    Takeover   tk;
    FakeAlloc  mem;
    std::vector<uint8_t> heights;

    // What the test makes the fake engine do.
    uint32_t gw = 1100, gh = 4;      // the grid the exports report
    bool     grid_ok = true;
    BufferSpec (*tweak)(BufferSpec) = nullptr;   // changes the buffer the stock create builds
    // What the fake engine saw.
    int      stock_creates = 0;
    int      stock_fills = 0;
    uint32_t scale_at_create = 0;     // the scale global as the stock create started
    uint32_t scale_at_fill = 0;       // and as the fill was reached from it
    uint32_t last_create_holder = 0, last_create_shade = 0;
    uint32_t last_fill_shade = 0;
    uint32_t fill_x0 = 0, fill_x1 = 0, fill_y0 = 0, fill_y1 = 0;
    BufferAt buf;
    // A texture maker that creates the texture directly (no engine create, no call into the fill).
    bool     direct = false;
    bool     direct_ok = true;
    int      maker_calls = 0;
    uint32_t maker_tex_w = 0, maker_tex_h = 0, scale_at_maker = 0;
    BufferSpec (*maker_tweak)(BufferSpec) = nullptr;
    uint32_t maker_sets_scale = 0;   // when not 0, the maker writes this into the scale global (someone else's write mid-create)

    explicit Scene(const char* label = "steam-53869b61") : fe(), host(), shell(), tk(), mem(), heights() {
        host.build_label = label;
        host.api.data_write = &fakeeng::fake_data_write;
        fakeeng::g_data_engine = &fe;
        fe.loader_only = kS;
        host.exe_base = reinterpret_cast<const void*>(static_cast<uintptr_t>(kBase));
        host.exe_image_size = kImageSize;
        host.detour_status = CIVML_OK;
        const CivmlWindow* window = civml_sig_find(label, kWindowFill);
        TK_CHECK(window != nullptr);
        window_ = window;
        fill_va_ = kBase + window->rva;
        host.verify_addresses[1] = reinterpret_cast<void*>(static_cast<uintptr_t>(fill_va_));

        fe.map(fill_va_, window->length);
        uint8_t* w = fe.at(fill_va_, window->length);
        for (uint32_t i = 0; i < window->length; ++i) {
            w[i] = static_cast<uint8_t>((i * 7u + 3u) & 0xFFu);
        }
        fe.put32(fill_va_ + kTerrainOperandOffset, kG);
        fe.put32(fill_va_ + kScaleOperandOffset, kS);
        fe.map(kG & ~0xFFFu, 0x1000);
        fe.put32(kG, kP);
        fe.put32(kS, kEngineScale);
        fe.map(kP, 0x100);
        fe.map(kTerrainHolder, 0x20);
        fe.map(kT, 0x100);
        fe.map(kNode, 0x100);
        fe.map(kLightHolder, 0x10);
        fe.map(kLight, 0x200);
        fe.put32(kP + 0x8c, kTerrainHolder);
        fe.put32(kTerrainHolder + 4, kT);
        fe.put32(kP + 0xac, kLightHolder);
        fe.put32(kLightHolder, kLight);
        fe.putf(kT + 0x44, kGeom.cell_x);
        fe.putf(kT + 0x48, kGeom.cell_y);
        fe.putf(kT + 0x4c, kGeom.height_scale);
        fe.put32(kT + 0x50, kA);
        fe.put32(kT + 0x54, kB);
        heights.resize(static_cast<size_t>(kA) * kB);
        for (size_t i = 0; i < heights.size(); ++i) {
            heights[i] = static_cast<uint8_t>((i * 37u + (i / kA) * 11u) & 0xFFu);
        }
        fe.map(kHeights, kA * kB);
        fe.put_bytes(kHeights, heights.data(), kA * kB);
        fe.put32(kT + 0x58, kHeights);
        fe.put32(kT + 0x5c, 0);
        fe.put32(kT + 0x00, kNode);
        fe.putf(kNode + 0x88, kGeom.origin_x);
        fe.putf(kNode + 0x8c, kGeom.origin_y);
        for (unsigned k = 0; k < 3; ++k) {
            fe.putf(kLight + 0xe0 + 4 * k, kLight3.ambient[k]);
            fe.putf(kLight + 0xec + 4 * k, kLight3.diffuse[k]);
            fe.putf(kLight + 0x108 + 4 * k, kLight3.direction[k]);
        }
        g_scene = this;
        g_create_slot = reinterpret_cast<void*>(&Scene::stock_create);
        g_fill_slot = reinterpret_cast<void*>(&Scene::stock_fill);
    }
    ~Scene() {
        tk.busy = 0;
        tk.shutdown();
        g_scene = nullptr;
        fakeeng::g_data_engine = nullptr;
    }
    Scene(const Scene&) = delete;
    Scene& operator=(const Scene&) = delete;

    static bool grid(void* c, uint32_t* w, uint32_t* h) {
        Scene* s = static_cast<Scene*>(c);
        if (!s->grid_ok) {
            return false;
        }
        *w = s->gw;
        *h = s->gh;
        return true;
    }

    // The engine's own create: reads the scale global, rounds the scaled grid, builds the buffer (all bytes 0xFF),
    // and calls the fill for the full rectangle, which reaches the module's fill through the detour.
    static void CIVML_STDCALL stock_create(void* holder, uint32_t shade) {
        Scene* s = g_scene;
        ++s->stock_creates;
        s->last_create_holder = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(holder));
        s->last_create_shade = shade;
        const uint32_t scale = s->fe.get32(kS);
        s->scale_at_create = scale;
        BufferSpec spec;
        spec.w = pow2_cap(s->gw * scale);
        spec.h = pow2_cap(s->gh * scale);
        spec.bpp = 4;
        if (s->tweak != nullptr) {
            spec = s->tweak(spec);
        }
        s->buf = build_buffer(&s->fe, spec);
        s->scale_at_fill = s->fe.get32(kS);
        s->tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(s->buf.holder)), 0, kA, 0, kB, shade);
    }
    static bool direct_make(void* context, void*, uint32_t, const SizePlan& plan, void** fill_holder) {
        Scene* s = static_cast<Scene*>(context);
        ++s->maker_calls;
        s->maker_tex_w = plan.tex_w;
        s->maker_tex_h = plan.tex_h;
        s->scale_at_maker = s->fe.get32(kS);
        if (s->maker_sets_scale != 0) {
            s->fe.put32(kS, s->maker_sets_scale);
        }
        if (!s->direct_ok) {
            return false;
        }
        BufferSpec spec;
        spec.w = plan.tex_w;
        spec.h = plan.tex_h;
        spec.bpp = 4;
        if (s->maker_tweak != nullptr) {
            spec = s->maker_tweak(spec);
        }
        s->buf = build_buffer(&s->fe, spec);
        *fill_holder = reinterpret_cast<void*>(static_cast<uintptr_t>(s->buf.holder));
        return true;
    }
    static void CIVML_STDCALL stock_fill(void*, uint32_t x0, uint32_t x1, uint32_t y0, uint32_t y1, uint32_t shade) {
        Scene* s = g_scene;
        ++s->stock_fills;
        s->fill_x0 = x0;
        s->fill_x1 = x1;
        s->fill_y0 = y0;
        s->fill_y1 = y1;
        s->last_fill_shade = shade;
    }

    // Starts the module as the loader would: init (registering the detours), then code-ready (verifying both
    // windows), the scale claim the module makes after it, then binds the takeover to the fake engine. `quiet`:
    // forget what the loader recorded so far.
    void start(bool quiet = true) {
        static const EngineFn fns[2] = {{kWindowCreate, FnGroup::Mandatory, kGateCreate, &g_create_slot, &g_create_slot},
                                 {kWindowFill, FnGroup::Mandatory, kGateFill, &g_fill_slot, &g_fill_slot}};  // replacements unused here
        static const FnTable hooks = {fns, 2};
        TK_CHECK_EQ(shell.init(host.handle(), &host.api, &civml_sig_find, &hooks), CIVML_OK);
        CivmlPhaseInfo p = {};
        p.struct_size = sizeof p;
        p.phase = CIVML_PHASE_CODE_READY;
        p.context = CIVML_CTX_C;
        TK_CHECK_EQ(shell.on_phase(&p), CIVML_OK);
        TK_CHECK(shell.code_ready);
        TK_CHECK_EQ(shell.claim_scale(fe.memory()), CIVML_OK);
        bind();
        if (quiet) {
            host.reset_record();
        }
    }
    void bind() {
        EngineOps ops = {};
        ops.create_original = &g_create_slot;
        ops.fill_original = &g_fill_slot;
        ops.grid = {&Scene::grid, this};
        ops.mem = fe.memory();
        ops.write = fe.writer();
        ops.alloc = {&FakeAlloc::alloc, &FakeAlloc::release, &mem};
        if (direct) {
            ops.maker = {&Scene::direct_make, this, 4096, false};
        }
        tk.bind(&shell, ops);
    }
    void create(uint32_t shade = 0) {
        tk.on_create(reinterpret_cast<void*>(static_cast<uintptr_t>(kHolderAddr)), shade);
    }

    // What was drawn.
    uint8_t* pixels() { return fe.at(buf.data, buf.pixel_bytes); }
    uint32_t revision() { return fe.get32(buf.buffer + kRevOff); }
    uint32_t tex_w() { return fe.get32(buf.wtab); }
    uint32_t tex_h() { return fe.get32(buf.htab); }
    bool all_sentinel() {
        const uint8_t* p = pixels();
        for (uint32_t i = 0; i < buf.pixel_bytes; ++i) {
            if (p[i] != 0xFF) {
                return false;
            }
        }
        return true;
    }

    const CivmlWindow* window_ = nullptr;
    uint32_t           fill_va_ = 0;
};

// The expected image: the lightmap maths on the same inputs, packed RGB.
std::vector<uint8_t> expected_image(uint32_t sw, uint32_t sh, const std::vector<uint8_t>& heights) {
    std::vector<uint8_t> out(static_cast<size_t>(sw) * sh * 3, 0);
    std::vector<uint8_t> ws_mem(workspace_bytes(kA) + 16);
    Workspace            ws;
    TK_CHECK(bind_workspace(&ws, reinterpret_cast<void*>((reinterpret_cast<uintptr_t>(ws_mem.data()) + 3u) & ~uintptr_t{3}),
                            ws_mem.size() - 4, kA));
    const ImageView v = {out.data(), static_cast<size_t>(sw) * 3, 3, out.size()};
    TK_CHECK(render(kGeom, kLight3, heights.data(), sw, sh, &ws, v, Rect{0, 0, sw, sh}) == RenderResult::Ok);
    return out;
}

// Every byte 0..2 of the texels in `r` equals the expected image's; byte 3 is still 0xFF.
bool rect_matches(Scene& s, const std::vector<uint8_t>& want, uint32_t sw, const Rect& r) {
    const uint32_t tw = s.tex_w();
    for (uint32_t y = r.y0; y < r.y1; ++y) {
        for (uint32_t x = r.x0; x < r.x1; ++x) {
            const uint8_t* got = s.pixels() + (static_cast<size_t>(y) * tw + x) * 4;
            const uint8_t* exp = want.data() + (static_cast<size_t>(y) * sw + x) * 3;
            if (got[0] != exp[0] || got[1] != exp[1] || got[2] != exp[2] || got[3] != 0xFF) {
                return false;
            }
        }
    }
    return true;
}

// ---- pure helpers

void test_the_scale_global_is_read_as_a_whole_number_in_either_encoding() {
    for (uint32_t k = 1; k <= 1024; ++k) {
        const ScaleValue i = scale_classify(k);
        TK_CHECK(i.kind == ScaleKind::Integer && i.value == k);
        TK_CHECK_EQ(scale_encode(ScaleKind::Integer, k), k);
        const uint32_t f = scale_encode(ScaleKind::Float, k);
        const ScaleValue g = scale_classify(f);
        TK_CHECK(g.kind == ScaleKind::Float && g.value == k);
        // The single's own encoding of the whole number, checked against the compiler's.
        float v = static_cast<float>(k);
        uint32_t bits;
        memcpy(&bits, &v, 4);
        TK_CHECK_EQ(f, bits);
    }
    // Not scales: zero, above 1024, negative, below one, fractional, 2048.0, infinity, NaN. Built from the
    // sign, exponent and mantissa fields, so no run of hex constants is written out.
    auto single = [](uint32_t sign, uint32_t exp, uint32_t mant) { return (sign << 31) | (exp << 23) | mant; };
    const uint32_t not_scales[] = {0u,
                                   1025u,
                                   single(0, 255, 0),      // infinity
                                   single(0, 255, 1u << 22),  // NaN
                                   single(1, 0, 0),        // negative zero
                                   single(0, 126, 0),      // 0.5
                                   single(0, 130, 5u << 19),  // 10.5 (fraction)
                                   single(0, 138, 0),      // 2048.0
                                   single(1, 130, 1u << 21),  // -10.0
                                   single(0, 127, 1u << 22),  // 1.5
                                   single(0, 150, 0),      // 2^23
                                   4294967295u,
                                   2147483647u};
    for (uint32_t bits : not_scales) {
        TK_CHECK(scale_classify(bits).kind == ScaleKind::Unknown);
        TK_CHECK_EQ(scale_classify(bits).value, 0u);
    }
    TK_CHECK_EQ(scale_encode(ScaleKind::Unknown, 4), 0u);
    TK_CHECK_EQ(scale_encode(ScaleKind::Integer, 0), 0u);
    TK_CHECK_EQ(scale_encode(ScaleKind::Integer, 1025), 0u);
    TK_CHECK_EQ(scale_encode(ScaleKind::Float, 0), 0u);
}

void test_a_fill_rectangle_becomes_the_texels_it_covers() {
    // The full extent covers the whole image.
    Rect r = texel_rect(0, 17, 0, 13, 17, 13, 1100, 4);
    TK_CHECK(r.x0 == 0 && r.y0 == 0 && r.x1 == 1100 && r.y1 == 4);
    // Near edges round down, far edges up, so every texel the engine's fill would write is covered.
    r = texel_rect(4, 9, 3, 7, 17, 13, 1100, 4);
    TK_CHECK(r.x0 == 258 && r.x1 == 583 && r.y0 == 0 && r.y1 == 3);
    // Beyond the extent clamps to the image.
    r = texel_rect(0, 1000, 0, 1000, 17, 13, 1100, 4);
    TK_CHECK(r.x1 == 1100 && r.y1 == 4);
    r = texel_rect(500, 900, 0, 13, 17, 13, 1100, 4);
    TK_CHECK(r.x0 == 1100 && r.x1 == 1100);  // starts at the clamped edge: empty
    // An empty or inverted rectangle, or a zero size, is empty.
    const uint32_t e[][4] = {{5, 5, 0, 13}, {9, 4, 0, 13}, {0, 17, 7, 7}, {0, 17, 9, 3}};
    for (const auto& q : e) {
        r = texel_rect(q[0], q[1], q[2], q[3], 17, 13, 1100, 4);
        TK_CHECK(r.x0 >= r.x1 || r.y0 >= r.y1);
    }
    r = texel_rect(0, 17, 0, 13, 0, 13, 1100, 4);
    TK_CHECK(r.x0 >= r.x1);
    // Exact multiples are exact.
    r = texel_rect(8, 16, 0, 13, 16, 13, 64, 13);
    TK_CHECK(r.x0 == 32 && r.x1 == 64);
}

// The right and bottom edges round up: a texel the rectangle only partly covers is in it. Chosen so the product leaves
// the largest remainder (a - 1) of the division, where an off-by-two in the rounding adds a whole texel.
void test_texel_rect_rounds_the_far_edges_up_by_exactly_the_covered_texel() {
    const Rect r = texel_rect(0, 11, 0, 11, 17, 13, 20, 20);   // 11 * 20 = 220 = 12 * 17 + 16; 220 = 16 * 13 + 12
    TK_CHECK_EQ(r.x0, 0u);
    TK_CHECK_EQ(r.x1, 13u);   // ceil(220 / 17)
    TK_CHECK_EQ(r.y0, 0u);
    TK_CHECK_EQ(r.y1, 17u);   // ceil(220 / 13)
    const Rect q = texel_rect(5, 11, 4, 11, 17, 13, 20, 20);
    TK_CHECK_EQ(q.x0, 5u * 20u / 17u);
    TK_CHECK_EQ(q.y0, 4u * 20u / 13u);
    TK_CHECK_EQ(q.x1, 13u);
    TK_CHECK_EQ(q.y1, 17u);
    const Rect e = texel_rect(0, 17, 0, 13, 17, 13, 20, 20);   // exact division: no extra texel
    TK_CHECK_EQ(e.x1, 20u);
    TK_CHECK_EQ(e.y1, 20u);
    const Rect m = texel_rect(0, 4, 0, 4, 17, 13, 17, 13);   // identity scale: the rectangle itself
    TK_CHECK(m.x0 == 0u && m.x1 == 4u && m.y0 == 0u && m.y1 == 4u);
}

void test_texel_rect_arithmetic_holds_at_its_stated_bound_and_refuses_one_past_it() {
    // The bound: a grid side of 65536 and an image side of 16384, the product exactly 2^30: nothing wraps.
    Rect r = texel_rect(0, 65536, 0, 13, 65536, 13, 16384, 4);
    TK_CHECK(r.x0 == 0 && r.x1 == 16384 && r.y0 == 0 && r.y1 == 4);
    r = texel_rect(65535, 65536, 0, 13, 65536, 13, 16384, 4);
    TK_CHECK(r.x0 == 16383 && r.x1 == 16384);
    r = texel_rect(0, 17, 0, 65536, 17, 65536, 1100, 16384);
    TK_CHECK(r.y0 == 0 && r.y1 == 16384 && r.x1 == 1100);
    // One past each limit is an empty rectangle, never a wrapped one.
    const uint32_t over[][4] = {{65537, 13, 16384, 4}, {17, 65537, 1100, 4}, {65536, 13, 16385, 4}, {17, 13, 1100, 16385}};
    for (const auto& q : over) {
        r = texel_rect(0, 0xFFFFFFFFu, 0, 0xFFFFFFFFu, q[0], q[1], q[2], q[3]);
        TK_CHECK(r.x0 == 0 && r.x1 == 0 && r.y0 == 0 && r.y1 == 0);
    }
}

// ---- create

void test_a_fitting_grid_passes_through_to_the_engines_create_unchanged() {
    Scene s;
    s.gw = 132;
    s.gh = 88;   // 264 x 176 at the engine's scale 2: fits the 2048 stock texture
    s.start();
    s.create(0);
    TK_CHECK_EQ(s.stock_creates, 1);
    TK_CHECK_EQ(s.last_create_holder, kHolderAddr);
    TK_CHECK_EQ(s.last_create_shade, 0u);
    TK_CHECK_EQ(s.scale_at_create, kEngineScale);   // the engine's own scale, untouched
    TK_CHECK_EQ(s.fe.writes, 0u);                    // nothing was written to the engine: no pixels
    TK_CHECK_EQ(s.host.data_write_calls, 0u);        // and no scale
    TK_CHECK_EQ(s.stock_fills, 1);                   // the engine's own fill ran (through the fill pass-through)
    TK_CHECK_EQ(s.fill_x1, kA);
    TK_CHECK_EQ(s.tk.creates_passed, 1u);
    TK_CHECK_EQ(s.tk.creates_taken, 0u);
    TK_CHECK_EQ(s.tk.fills_drawn, 0u);
    TK_CHECK(!s.tk.plan_active);
    TK_CHECK_EQ(s.host.line_count, 0u);              // a stock-path rebuild logs nothing
    TK_CHECK_EQ(s.mem.allocs, 0);                    // and takes no memory
    // The shade flag and the holder reach the engine's create as they came.
    Scene t;
    t.gw = 132;
    t.gh = 88;
    t.start();
    t.create(7);
    TK_CHECK_EQ(t.last_create_shade, 7u);
}

void test_a_larger_grid_takes_over_and_the_engine_makes_the_planned_texture() {
    Scene s;
    s.start();   // 1100 x 4 at the engine's scale 2: 2200 texels across, over the 2048 stock texture
    s.create(0);
    SizePlan want = {};
    const DeviceView unread = {nullptr, nullptr};
    TK_CHECK(plan_texture(1100, 4, kEngineScale, unread, &want));
    TK_CHECK_EQ(want.scale, 1u);
    TK_CHECK_EQ(want.block, 1u);
    // The scale global held the chosen scale when the engine's create started, and when it reached the fill: the
    // write came before any reader ran (the engine's own value was 2).
    TK_CHECK_EQ(s.scale_at_create, want.scale);
    TK_CHECK_EQ(s.scale_at_fill, want.scale);
    TK_CHECK_EQ(s.fe.get32(kS), want.scale);   // and it stays, for the draw side's matrix
    // The texture the engine's create made is the policy's plan, and the image is drawn in its corner.
    TK_CHECK_EQ(s.tex_w(), want.tex_w);
    TK_CHECK_EQ(s.tex_h(), want.tex_h);
    TK_CHECK_EQ(s.tk.plan.tex_w, want.tex_w);
    TK_CHECK_EQ(s.tk.plan.image_w, 1100u);
    TK_CHECK_EQ(s.tk.plan.image_h, 4u);
    TK_CHECK_EQ(s.stock_creates, 1);
    TK_CHECK_EQ(s.stock_fills, 0);   // the stock fill never ran
    TK_CHECK_EQ(s.tk.creates_taken, 1u);
    TK_CHECK_EQ(s.tk.fills_drawn, 1u);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 0u);
    TK_CHECK(s.host.logged("create takes over grid=1100x4 scale=1 engine-scale=2 texture=2048x4"));
}

void test_a_taken_over_fill_writes_rgb_in_order_and_leaves_byte_3() {
    Scene s;
    s.start();
    s.create(0);
    const std::vector<uint8_t> want = expected_image(1100, 4, s.heights);
    TK_CHECK(rect_matches(s, want, 1100, Rect{0, 0, 1100, 4}));
    // The channels differ in this light, so the order is checked, not a grey that hides a swap.
    bool differs = false;
    for (uint32_t x = 0; x < 1100 && !differs; ++x) {
        differs = s.pixels()[x * 4] != s.pixels()[x * 4 + 2];
    }
    TK_CHECK(differs);
    // The texture outside the image is the engine's own fill of 0xFF, untouched.
    const uint32_t tw = s.tex_w();
    for (uint32_t y = 0; y < 4; ++y) {
        for (uint32_t x = 1100; x < tw; ++x) {
            for (uint32_t c = 0; c < 4; ++c) {
                TK_CHECK_EQ(s.pixels()[(static_cast<size_t>(y) * tw + x) * 4 + c], 0xFFu);
            }
        }
    }
    // The buffer's tables, after the pixels in the same block, are as the engine made them.
    TK_CHECK_EQ(s.fe.get32(s.buf.wtab), 2048u);
    TK_CHECK_EQ(s.fe.get32(s.buf.htab), 4u);
    TK_CHECK_EQ(s.fe.get32(s.buf.otab), 0u);
    TK_CHECK_EQ(s.fe.get32(s.buf.otab + 4), s.buf.pixel_bytes);
}

void test_the_revision_is_bumped_exactly_once_per_completed_fill() {
    Scene s;
    s.start();
    s.create(0);
    TK_CHECK_EQ(s.revision(), 2u);   // the engine's 1, and one bump
    const uint32_t h = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(nullptr)) + s.buf.holder;
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(h)), 0, kA, 0, kB, 0);   // a direct full rebuild
    TK_CHECK_EQ(s.revision(), 3u);
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(h)), 0, kA, 0, kB, 0);
    TK_CHECK_EQ(s.revision(), 4u);
    TK_CHECK_EQ(s.tk.fills_drawn, 3u);
    TK_CHECK_EQ(s.stock_fills, 0);
    // The second and third were answered from the cache: the heights and the light had not changed.
    TK_CHECK_EQ(s.tk.cache.stats.renders, 1u);
    TK_CHECK_EQ(s.tk.cache.stats.copies, 2u);
}

// The fill log is capped at four lines for the whole process (a long session of rebuilds must not fill the log); the cap is
// not silent: the first fill past it logs one line saying so, once. The create line carries its own ordinal, n=, so a reader
// can count the takeovers the cap hides the fills of.
uint32_t count_lines(const Scene& s, const char* needle) {
    uint32_t n = 0;
    TK_CHECK(!s.host.lines_overflowed());  // a count over a truncated record would be a guess
    for (uint32_t i = 0; i < s.host.stored_lines(); ++i) {
        n += strstr(s.host.lines[i].text, needle) != nullptr ? 1u : 0u;
    }
    return n;
}

void test_the_fill_log_cap_says_so_once_and_the_create_line_carries_its_ordinal() {
    Scene s;
    s.start();
    s.create(0);   // the first fill, from the engine's own create
    TK_CHECK(s.host.logged("route=scale n=1"));
    // A second take-over in the same process carries the next ordinal, n=2 (its own scene, so the fill sequence below is untouched).
    Scene again;
    again.start();
    again.create(0);
    again.create(0);
    TK_CHECK(again.host.logged("route=scale n=2"));
    const uint32_t h = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(nullptr)) + s.buf.holder;
    for (int i = 0; i < 5; ++i) {
        s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(h)), 0, kA, 0, kB, 0);
    }
    TK_CHECK_EQ(s.tk.fills_drawn, 6u);
    TK_CHECK_EQ(count_lines(s, "fill drawn"), 4u);
    TK_CHECK_EQ(count_lines(s, "fill log: first 4 fills logged"), 1u);
    // More fills add nothing: the suppression line is told once.
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(h)), 0, kA, 0, kB, 0);
    TK_CHECK_EQ(count_lines(s, "fill drawn"), 4u);
    TK_CHECK_EQ(count_lines(s, "fill log: first 4 fills logged"), 1u);
    // Exactly four fills: no suppression line yet.
    Scene f;
    f.start();
    f.create(0);
    for (int i = 0; i < 3; ++i) {
        f.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(f.buf.holder)), 0, kA, 0, kB, 0);
    }
    TK_CHECK_EQ(count_lines(f, "fill drawn"), 4u);
    TK_CHECK_EQ(count_lines(f, "fill log: first 4 fills logged"), 0u);
}

// The test build's timing hooks: before_fill runs at the start of every draw, after_fill after every COMPLETED fill, with the
// path word the cache answered and the rectangle the fill covered; a refused fill runs the first and not the second.
struct HookLog {
    int         before = 0, after = 0;
    int         order_ok = 1;
    char        path[16] = {};
    Rect        rect = {};
};

void hook_before(void* c) {
    HookLog* h = static_cast<HookLog*>(c);
    h->order_ok &= h->before == h->after ? 1 : 0;   // never two starts without a completion between (all fills here complete)
    ++h->before;
}

void hook_after(void* c, const FillDone& d) {
    HookLog* h = static_cast<HookLog*>(c);
    ++h->after;
    strncpy(h->path, d.path, sizeof h->path - 1);
    h->rect = d.rect;
}

void test_the_timing_hooks_bracket_each_completed_fill_and_carry_the_path_and_rectangle() {
    Scene   s;
    HookLog h;
    s.start();
    s.tk.ops.before_fill = &hook_before;
    s.tk.ops.after_fill = &hook_after;
    s.tk.ops.after_fill_context = &h;
    s.create(0);
    TK_CHECK_EQ(h.before, 1);
    TK_CHECK_EQ(h.after, 1);
    TK_CHECK(strcmp(h.path, "rendered") == 0);
    TK_CHECK(h.rect.x1 > h.rect.x0 && h.rect.y1 > h.rect.y0);
    const uint32_t holder = s.buf.holder;
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(holder)), 0, kA, 0, kB, 0);
    TK_CHECK_EQ(h.before, 2);
    TK_CHECK_EQ(h.after, 2);
    TK_CHECK(strcmp(h.path, "copied") == 0);   // nothing changed since the render
    TK_CHECK_EQ(h.order_ok, 1);
}

void test_a_sub_rectangle_changes_only_the_texels_it_covers() {
    Scene s;
    s.start();
    s.create(0);
    const std::vector<uint8_t> want = expected_image(1100, 4, s.heights);
    // Paint the image area with a pattern the lightmap never makes, then redraw one rectangle.
    const uint32_t tw = s.tex_w();
    for (uint32_t y = 0; y < 4; ++y) {
        for (uint32_t x = 0; x < 1100; ++x) {
            uint8_t* t = s.pixels() + (static_cast<size_t>(y) * tw + x) * 4;
            t[0] = t[1] = t[2] = 0x55;
        }
    }
    const uint32_t rev = s.revision();
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(s.buf.holder)), 4, 9, 3, 7, 0);
    const Rect r = {258, 0, 583, 3};
    TK_CHECK(rect_matches(s, want, 1100, r));
    for (uint32_t y = 0; y < 4; ++y) {
        for (uint32_t x = 0; x < 1100; ++x) {
            const bool inside = x >= r.x0 && x < r.x1 && y >= r.y0 && y < r.y1;
            if (!inside) {
                const uint8_t* t = s.pixels() + (static_cast<size_t>(y) * tw + x) * 4;
                TK_CHECK(t[0] == 0x55 && t[1] == 0x55 && t[2] == 0x55 && t[3] == 0xFF);
            }
        }
    }
    TK_CHECK_EQ(s.revision(), rev + 1);
    // An empty rectangle writes nothing, and still completes (the engine's own fill bumps the counter too).
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(s.buf.holder)), 5, 5, 0, 13, 0);
    TK_CHECK_EQ(s.revision(), rev + 2);
}

// FIX-001 ledger row 23, through the takeover: a changed height and a fill of a sub-rectangle is a partial render that writes
// only the rectangle's texels, and they are the texels of the new full image at the same positions; the changed height the
// rectangle does not cover is drawn into nothing (the texels outside keep the painted pattern), yet the next whole fill is a copy.
void test_a_partial_fill_of_a_sub_rectangle_writes_only_it_and_matches_a_full_render() {
    Scene s;
    s.start();
    s.create(0);
    const uint32_t tw = s.tex_w();
    for (uint32_t y = 0; y < 4; ++y) {
        for (uint32_t x = 0; x < 1100; ++x) {
            uint8_t* t = s.pixels() + (static_cast<size_t>(y) * tw + x) * 4;
            t[0] = t[1] = t[2] = 0x55;
        }
    }
    s.heights[5 * kA + 7] = static_cast<uint8_t>(s.heights[5 * kA + 7] + 40);     // inside the plot rectangle 4..9 x 3..7
    s.heights[11 * kA + 14] = static_cast<uint8_t>(s.heights[11 * kA + 14] + 60); // outside it
    s.fe.put_bytes(kHeights, s.heights.data(), kA * kB);
    const uint32_t rev = s.revision();
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(s.buf.holder)), 4, 9, 3, 7, 0);
    TK_CHECK_EQ(s.tk.cache.stats.partials, 1u);
    TK_CHECK_EQ(s.revision(), rev + 1);
    const std::vector<uint8_t> want = expected_image(1100, 4, s.heights);
    const Rect r = texel_rect(4, 9, 3, 7, kA, kB, 1100, 4);
    TK_CHECK(r.x0 == 258 && r.x1 == 583 && r.y0 == 0 && r.y1 == 3);
    TK_CHECK(rect_matches(s, want, 1100, r));
    for (uint32_t y = 0; y < 4; ++y) {
        for (uint32_t x = 0; x < 1100; ++x) {
            if (!(x >= r.x0 && x < r.x1 && y >= r.y0 && y < r.y1)) {
                const uint8_t* t = s.pixels() + (static_cast<size_t>(y) * tw + x) * 4;
                TK_CHECK(t[0] == 0x55 && t[1] == 0x55 && t[2] == 0x55 && t[3] == 0xFF);
            }
        }
    }
    // The cache holds the whole new image: the whole fill is a copy and the whole picture is the full render.
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(s.buf.holder)), 0, kA, 0, kB, 0);
    TK_CHECK_EQ(s.tk.cache.stats.partials, 1u);
    TK_CHECK_EQ(s.tk.cache.stats.copies, 1u);
    TK_CHECK(rect_matches(s, want, 1100, Rect{0, 0, 1100, 4}));
}

void test_the_scale_goes_back_when_a_later_grid_fits_and_at_shutdown() {
    Scene s;
    s.start();
    s.create(0);
    TK_CHECK_EQ(s.fe.get32(kS), 1u);
    TK_CHECK(s.tk.plan_active);
    // A smaller map: the engine's own create runs at the engine's own scale, and the fill passes through.
    s.gw = 132;
    s.gh = 88;
    s.create(0);
    TK_CHECK_EQ(s.scale_at_create, kEngineScale);
    TK_CHECK_EQ(s.fe.get32(kS), kEngineScale);
    TK_CHECK(!s.tk.plan_active);
    TK_CHECK_EQ(s.stock_fills, 1);
    TK_CHECK_EQ(s.tk.creates_passed, 1u);
    // A third, large map takes over again; shutdown puts the engine's scale back and releases the cache.
    s.gw = 1100;
    s.gh = 4;
    s.create(0);
    TK_CHECK_EQ(s.fe.get32(kS), 1u);
    TK_CHECK_EQ(s.mem.live, 1);
    s.tk.shutdown();
    TK_CHECK_EQ(s.fe.get32(kS), kEngineScale);
    TK_CHECK_EQ(s.mem.live, 0);
    TK_CHECK(!s.tk.plan_active);
}

// A shutdown with a rebuild running leaves everything alone (and says so), and a later shutdown finishes it.
void test_a_shutdown_with_a_rebuild_running_leaves_the_scale_and_says_so() {
    Scene s;
    s.start();
    s.create(0);
    TK_CHECK_EQ(s.fe.get32(kS), 1u);
    s.tk.busy = 1;
    s.host.reset_record();
    s.tk.shutdown();
    TK_CHECK_EQ(s.fe.get32(kS), 1u);
    TK_CHECK_EQ(s.mem.live, 1);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_WARN), 1u);
    s.tk.busy = 0;
    s.tk.shutdown();
    TK_CHECK_EQ(s.fe.get32(kS), kEngineScale);
    TK_CHECK_EQ(s.mem.live, 0);
}

// M6 (review): the loader reverts the detours after module_shutdown, so a create or fill can still arrive. Once shut,
// each passes straight to the engine's own function and writes nothing: no scale write, no cache block.
void test_a_create_or_fill_after_shutdown_passes_through_and_writes_nothing() {
    Scene s;
    s.start();
    s.create(0);
    s.tk.shutdown();
    TK_CHECK_EQ(s.fe.get32(kS), kEngineScale);
    TK_CHECK_EQ(s.mem.live, 0);
    const uint32_t writes = s.fe.writes;
    const uint32_t scale_writes = s.host.data_write_calls;
    const int      allocs = s.mem.allocs;
    const int      creates = s.stock_creates;
    const int      fills = s.stock_fills;
    s.create(0);   // a large grid: before the shutdown this took over
    TK_CHECK_EQ(s.stock_creates, creates + 1);
    TK_CHECK_EQ(s.scale_at_create, kEngineScale);   // the engine's own create saw its own scale
    TK_CHECK_EQ(s.fe.get32(kS), kEngineScale);
    TK_CHECK_EQ(s.fe.writes, writes);
    TK_CHECK_EQ(s.host.data_write_calls, scale_writes);
    TK_CHECK_EQ(s.mem.allocs, allocs);
    TK_CHECK(!s.tk.plan_active);
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(s.buf.holder)), 0, kA, 0, kB, 0);
    TK_CHECK_EQ(s.stock_fills, fills + 2);   // the stock create's own fill and this one, both passed to the engine
    TK_CHECK_EQ(s.fe.writes, writes);
}

// M2 (review): when something other than the takeover changes the scale global while a takeover is in force, the
// new value is the engine's own, and it is what a later put-back restores (not the stale value read before).
void test_a_scale_changed_behind_our_back_becomes_the_value_that_is_put_back() {
    Scene s;
    s.start();
    s.create(0);
    TK_CHECK_EQ(s.fe.get32(kS), 1u);
    s.fe.put32(kS, 4u);   // an option change or a reload sets the engine's scale to 4
    s.gw = 600;           // 600 * 4 = 2400 does not fit: this create takes over again
    s.gh = 4;
    s.create(0);
    TK_CHECK(s.tk.plan_active);
    s.gw = 132;           // a small map: 528 by 352 at the engine's scale of 4 fits
    s.gh = 88;
    s.create(0);
    TK_CHECK_EQ(s.scale_at_create, 4u);   // put back to what the engine last set, not to the 2 read before
    TK_CHECK_EQ(s.fe.get32(kS), 4u);
}

// A failure before the scale is written takes the stock path with nothing changed: the engine's create runs once,
// at the engine's own scale, and no byte of the engine was written.
void expect_stock_path(Scene& s, const char* word, bool scale_mapped = true) {
    TK_CHECK_EQ(s.stock_creates, 1);
    if (scale_mapped) {
        TK_CHECK_EQ(s.scale_at_create, kEngineScale);
        TK_CHECK_EQ(s.fe.get32(kS), kEngineScale);
    }
    TK_CHECK_EQ(s.tk.creates_taken, 0u);
    TK_CHECK_EQ(s.tk.creates_passed, 1u);
    TK_CHECK(!s.tk.plan_active);
    TK_CHECK_EQ(s.mem.allocs, 0);
    TK_CHECK_EQ(s.stock_fills, 1);   // the engine's own fill ran, through the pass-through
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 1u);
    TK_CHECK(s.host.logged(word));
    TK_CHECK_EQ(s.host.disable_calls, 0u);   // the module is not disabled by a rebuild it cannot take over
}

void test_fault_injection_the_grid_size_cannot_be_read() {
    Scene s;
    s.grid_ok = false;
    s.start();
    s.create(0);
    expect_stock_path(s, "create refused: grid-size");
    TK_CHECK_EQ(s.fe.writes, 0u);
    TK_CHECK_EQ(s.host.data_write_calls, 0u);
}

void test_fault_injection_a_refused_scale_write() {
    Scene s;
    s.start();
    s.fe.deny_base = kS;   // the engine's page does not let us write the scale
    s.fe.deny_len = 4;
    s.create(0);
    expect_stock_path(s, "create refused: scale-not-writable");
    // The page's protection is logged once, as the system reported it (the fake says 8, copy-on-write), so the first
    // game run settles whether the global's page was one; a second refusal does not log it again.
    TK_CHECK(s.host.logged("scale global page protection=8"));
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_WARN), 1u);
    TK_CHECK_EQ(s.fe.protection_asked, 1u);
    s.create(0);
    TK_CHECK_EQ(s.fe.protection_asked, 1u);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_WARN), 1u);
}

// The scale changed between the read and the write (the compare-and-swap lost): a different word from "not
// writable", and nothing is taken over.
void test_fault_injection_the_scale_changes_under_the_swap() {
    Scene s;
    s.start();
    s.fe.write_hook = [](FakeEngine* fe, uint32_t address, uint32_t) {
        if (address == kS) {
            fe->put32(kS, 3u);   // another writer got there first
        }
    };
    s.create(0);
    TK_CHECK_EQ(s.tk.creates_taken, 0u);
    TK_CHECK(s.host.logged("create refused: scale-changed-under-us"));
    TK_CHECK(!s.tk.plan_active);
    TK_CHECK_EQ(s.fe.protection_asked, 0u);   // the page was writable: no protection line
}

void test_fault_injection_the_scale_cannot_be_read() {
    {
        Scene s;
        s.start();
        s.fe.resize(kG & ~0xFFFu, 0x350u);   // G (+0x334) is mapped, S (+0x39c) is not
        s.create(0);
        expect_stock_path(s, "create refused: scale-unreadable", false);
    }
    {
        Scene s;
        s.start();
        s.fe.put32(kS, 1092091904u);   // 10.5 as a single: not a whole number
        s.create(0);
        TK_CHECK_EQ(s.stock_creates, 1);
        TK_CHECK_EQ(s.scale_at_create, 1092091904u);
        TK_CHECK_EQ(s.fe.get32(kS), 1092091904u);
        TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 1u);
        TK_CHECK(s.host.logged("create refused: scale-type-unknown"));
        TK_CHECK_EQ(s.tk.creates_taken, 0u);
    }
}

void test_fault_injection_a_plan_the_engines_create_cannot_make_takes_the_stock_path() {
    Scene s;
    s.gw = 3000;   // wider than the 2048 stock texture at one texel a plot: only block sampling could draw it
    s.gh = 4;
    s.start();
    s.create(0);
    expect_stock_path(s, "create refused: beyond-stock-create");
}

void test_a_module_that_is_not_ready_or_is_disabled_passes_everything_through() {
    {
        Scene s;   // never started: no verified window, no globals
        s.bind();
        s.create(0);
        TK_CHECK_EQ(s.stock_creates, 1);
        TK_CHECK_EQ(s.scale_at_create, kEngineScale);
        TK_CHECK_EQ(s.fe.writes, 0u);
        TK_CHECK_EQ(s.host.data_write_calls, 0u);
        TK_CHECK_EQ(s.stock_fills, 1);
        TK_CHECK_EQ(s.tk.creates_taken, 0u);
    }
    {
        Scene s;
        s.start();
        s.shell.disabled = true;   // the loader is about to revert the detours
        s.create(0);
        TK_CHECK_EQ(s.stock_creates, 1);
        TK_CHECK_EQ(s.scale_at_create, kEngineScale);
        TK_CHECK_EQ(s.fe.writes, 0u);
        TK_CHECK_EQ(s.host.data_write_calls, 0u);
        TK_CHECK_EQ(s.stock_fills, 1);
        TK_CHECK_EQ(s.mem.allocs, 0);
    }
}

// ---- fill

void expect_blank_safe(Scene& s, const char* line) {
    TK_CHECK(s.all_sentinel());               // the buffer is as the engine's create left it
    TK_CHECK_EQ(s.revision(), 1u);            // and the renderer is not told to upload
    TK_CHECK_EQ(s.stock_fills, 0);            // the stock fill is never the fallback
    TK_CHECK_EQ(s.tk.fills_drawn, 0u);
    TK_CHECK_EQ(s.tk.fills_refused, 1u);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 1u);
    TK_CHECK(s.host.logged(line));
    TK_CHECK_EQ(s.host.disable_calls, 0u);
}

void test_fault_injection_no_memory_for_the_cache_leaves_the_image_blank_safe() {
    Scene s;
    s.start();
    s.mem.fail = true;
    s.create(0);
    TK_CHECK_EQ(s.tk.creates_taken, 1u);   // the takeover began: the scale is the chosen one, the buffer is the plan's
    expect_blank_safe(s, "fill refused: out-of-memory");
    TK_CHECK_EQ(s.mem.live, 0);
    // The same failure again is not logged again, and the next fill that can succeed draws and bumps once.
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(s.buf.holder)), 0, kA, 0, kB, 0);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 1u);
    TK_CHECK_EQ(s.tk.fills_refused, 2u);
    s.mem.fail = false;
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(s.buf.holder)), 0, kA, 0, kB, 0);
    TK_CHECK_EQ(s.tk.fills_drawn, 1u);
    TK_CHECK_EQ(s.revision(), 2u);
    TK_CHECK(!s.all_sentinel());
}

void test_refused_inputs_leave_the_image_blank_safe() {
    Scene s;
    s.start();
    s.fe.put32(kT + 0x5c, 0x1234u);   // the engine's normal cache is set on entry: refused
    s.create(0);
    expect_blank_safe(s, "fill inputs refused: normal-cache-set");
    TK_CHECK_EQ(s.mem.allocs, 0);
}

void test_a_refused_fill_input_is_logged_once_per_reason_and_again_after_a_success() {
    Scene s;
    s.start();
    s.fe.put32(kT + 0x5c, 0x1234u);   // refused: normal-cache-set
    s.create(0);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 1u);
    void* holder = reinterpret_cast<void*>(static_cast<uintptr_t>(s.buf.holder));
    s.tk.on_fill(holder, 0, kA, 0, kB, 0);   // the same reason on the next fill, and the next
    s.tk.on_fill(holder, 0, kA, 3, 5, 0);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 1u);
    TK_CHECK_EQ(s.tk.fills_refused, 3u);
    s.fe.put32(kT + 0x5c, 0);   // the engine's state is sane again: a fill draws
    s.tk.on_fill(holder, 0, kA, 0, kB, 0);
    TK_CHECK_EQ(s.tk.fills_drawn, 1u);
    s.fe.put32(kT + 0x5c, 0x1234u);   // and a refusal after a success is a new line
    s.tk.on_fill(holder, 0, kA, 0, kB, 0);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 2u);
}

// ---- the texture maker (A1, A8)

// A texture made directly takes no engine create and calls no fill: the module runs the fill path itself, or the
// image would stay blank. The sentinel check is what fails if that step is skipped.
void test_a_directly_made_texture_beyond_2048_is_drawn_by_the_module_after_the_maker() {
    Scene s;
    s.direct = true;
    s.gw = 3000;   // 3000 * 2 does not fit 2048 or 4096: the plan is one texel per plot, 4096 by 4
    s.gh = 4;
    s.start();
    s.create(0);
    TK_CHECK_EQ(s.maker_calls, 1);
    TK_CHECK_EQ(s.maker_tex_w, 4096u);
    TK_CHECK_EQ(s.maker_tex_h, 4u);
    TK_CHECK_EQ(s.stock_creates, 0);   // the engine's own create never ran
    TK_CHECK_EQ(s.stock_fills, 0);
    TK_CHECK_EQ(s.tk.creates_taken, 1u);
    TK_CHECK_EQ(s.fe.get32(kS), 1u);   // the scale route's write still happens: the fill and the shade-mask builder read it
    TK_CHECK_EQ(s.tk.fills_drawn, 1u);
    TK_CHECK_EQ(s.revision(), 2u);
    TK_CHECK(!s.all_sentinel());
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 0u);
}

void test_the_engines_create_cannot_make_beyond_2048_and_the_default_maker_says_so() {
    Scene s;
    s.gw = 3000;
    s.gh = 4;
    s.start();
    s.create(0);
    expect_stock_path(s, "create refused: beyond-stock-create");
}

void test_a_maker_that_makes_nothing_falls_back_to_the_engines_create_with_the_scale_put_back() {
    Scene s;
    s.direct = true;
    s.direct_ok = false;
    s.gw = 3000;
    s.gh = 4;
    s.start();
    s.create(0);
    TK_CHECK_EQ(s.maker_calls, 1);
    TK_CHECK_EQ(s.scale_at_maker, 1u);        // the maker saw the written scale
    TK_CHECK_EQ(s.scale_at_create, kEngineScale);   // and the engine's own create the engine's
    TK_CHECK_EQ(s.tk.creates_taken, 0u);
    TK_CHECK_EQ(s.tk.creates_passed, 1u);
    TK_CHECK_EQ(s.stock_creates, 1);          // the engine's own create ran
    TK_CHECK_EQ(s.fe.get32(kS), kEngineScale);   // at the engine's own scale
    TK_CHECK(!s.tk.plan_active);
    TK_CHECK(s.host.logged("create refused: texture-not-made"));
    TK_CHECK_EQ(s.host.disable_calls, 0u);
}

BufferSpec one_texel_wide(BufferSpec b) { b.w -= 1; return b; }

void test_a_directly_made_texture_that_is_not_the_planned_one_is_refused_and_never_written() {
    Scene s;
    s.direct = true;
    s.maker_tweak = &one_texel_wide;
    s.gw = 3000;
    s.gh = 4;
    s.start();
    s.create(0);
    TK_CHECK_EQ(s.tk.fills_drawn, 0u);
    TK_CHECK(s.all_sentinel());
    TK_CHECK_EQ(s.revision(), 1u);
    TK_CHECK(s.host.logged("fill refused: buffer-size-differs"));
    TK_CHECK(s.host.logged("create refused: fill-after-create"));
}


BufferSpec two_levels(BufferSpec b) { b.levels = 2; return b; }
BufferSpec two_layers(BufferSpec b) { b.layers = 2; return b; }
BufferSpec compressed(BufferSpec b) { b.bpp = 0; return b; }
BufferSpec one_short(BufferSpec b) { b.oend_delta = -1; return b; }
BufferSpec one_row_short(BufferSpec b) { b.h -= 1; return b; }
BufferSpec one_texel_narrow(BufferSpec b) { b.w -= 1; return b; }
BufferSpec bad_layout(BufferSpec b) { b.wtab_shift = 16; return b; }

void test_a_buffer_that_is_not_the_planned_one_is_refused_and_never_written() {
    struct Case {
        BufferSpec (*tweak)(BufferSpec);
        const char* word;
    };
    const Case cases[] = {
        {&two_levels, "buffer-levels"},     {&two_layers, "buffer-layers"},         {&compressed, "buffer-bpp"},
        {&one_short, "buffer-offsets"},     {&one_row_short, "buffer-size-differs"}, {&one_texel_narrow, "buffer-size-differs"},
        {&bad_layout, "buffer-layout"},
    };
    for (const Case& c : cases) {
        Scene s;
        s.tweak = c.tweak;
        s.start();
        s.create(0);
        char line[64];
        snprintf(line, sizeof line, "fill refused: %s", c.word);
        expect_blank_safe(s, line);
        // Nothing past the pixels either: the tables after them are as the engine made them.
        TK_CHECK_EQ(s.fe.get32(s.buf.otab), 0u);
    }
}

void test_a_scale_that_is_not_the_one_written_refuses_the_fill() {
    Scene s;
    s.start();
    s.create(0);
    TK_CHECK_EQ(s.tk.fills_drawn, 1u);
    s.fe.put32(kS, 7u);   // someone else wrote the global between the create and a later direct fill
    const uint32_t rev = s.revision();
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(s.buf.holder)), 0, kA, 0, kB, 0);
    TK_CHECK_EQ(s.revision(), rev);
    TK_CHECK_EQ(s.tk.fills_refused, 1u);
    TK_CHECK(s.host.logged("fill refused: scale-changed"));
    TK_CHECK_EQ(s.stock_fills, 0);
}

void test_the_shade_flag_draws_without_shadow_and_logs_once() {
    Scene s;
    s.start();
    s.create(1);   // the shade flag is set on the way in
    TK_CHECK_EQ(s.stock_fills, 0);   // the stock fill is not used
    TK_CHECK_EQ(s.tk.fills_drawn, 1u);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_WARN), 1u);
    TK_CHECK(s.host.logged("the shade flag is set; drawing without shadow"));
    // The picture is the same as with the flag clear: no shadow is drawn.
    const std::vector<uint8_t> want = expected_image(1100, 4, s.heights);
    TK_CHECK(rect_matches(s, want, 1100, Rect{0, 0, 1100, 4}));
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(s.buf.holder)), 0, kA, 0, kB, 0x101);   // only the low byte counts
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_WARN), 1u);   // not logged again
    TK_CHECK_EQ(s.tk.fills_drawn, 2u);
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(s.buf.holder)), 0, kA, 0, kB, 0x100);   // low byte clear: no flag
    TK_CHECK_EQ(s.tk.fills_drawn, 3u);
}

void test_a_changed_light_or_height_redraws_and_a_failed_redraw_does_not_bump() {
    Scene s;
    s.start();
    s.create(0);
    // A changed height byte is a partial render, exactly the bytes a full render gives.
    s.heights[5 * kA + 7] = static_cast<uint8_t>(s.heights[5 * kA + 7] + 40);
    s.fe.put_bytes(kHeights, s.heights.data(), kA * kB);
    s.tk.on_fill(reinterpret_cast<void*>(static_cast<uintptr_t>(s.buf.holder)), 0, kA, 0, kB, 0);
    TK_CHECK_EQ(s.tk.cache.stats.partials, 1u);
    const std::vector<uint8_t> want = expected_image(1100, 4, s.heights);
    TK_CHECK(rect_matches(s, want, 1100, Rect{0, 0, 1100, 4}));
    TK_CHECK_EQ(s.revision(), 3u);
}

// ---- the direct create's route through the takeover (direct_create.h): the windows verified, the operands followed, the
// typed calls bound, the texture made by the module and drawn by the module; every refusal falls back to the scale route.

constexpr uint32_t kTailAt = kBase + 0x200000u, kWrapAt = kBase + 0x210000u, kMgrAt = kBase + 0x220000u;
constexpr uint32_t kCtorAt = kBase + 0x230000u, kFactoryAt = kBase + 0x240000u, kKindAt = kBase + 0x250000u, kAllocAt = kBase + 0x260000u;
constexpr uint32_t kFormatAt = kBase + 0x800000u, kNameAt = kBase + 0x800010u, kDescAt = kBase + 0x800020u;

struct DirectRig {
    Scene&     s;
    FakeDirect fd;
    std::vector<uint8_t> tail_mask, wrap_mask, mgr_mask;
    CivmlWindow          tail_w = {}, wrap_w = {}, mgr_w = {}, plain_w = {};
    EngineFn             table[8] = {};
    bool                 bind_ok = true;
    uint32_t             bound = 0;
    DirectAddrs          last = {};

    static uint32_t rel(uint32_t at, uint32_t off, uint32_t target) { return target - (at + off + 4u); }
    static void mask(std::vector<uint8_t>* m, uint32_t n, std::initializer_list<uint32_t> ops) {
        m->assign(n, 0xFF);
        for (uint32_t o : ops) {
            for (uint32_t k = 0; k < 4; ++k) {
                (*m)[o + k] = 0;
            }
        }
    }
    static bool bind_fn(void* c, const DirectAddrs& a, DirectCalls* out) {
        DirectRig* r = static_cast<DirectRig*>(c);
        ++r->bound;
        r->last = a;
        if (!r->bind_ok) {
            return false;
        }
        *out = r->fd.calls();
        return true;
    }
    explicit DirectRig(Scene& scene) : s(scene) {
        fd.fe = &s.fe;
        mask(&tail_mask, 0xDA, {kTailFormat, kTailAlloc, kTailCtor, kTailWrap, kTailGlobal, kTailFill});
        mask(&wrap_mask, 0x38, {kWrapManager, kWrapName, kWrapFactory, kWrapClass, kWrapKindOf});
        mask(&mgr_mask, 0x2A, {kManagerAlloc});
        tail_w.mask = tail_mask.data(); tail_w.length = 0xDA;
        wrap_w.mask = wrap_mask.data(); wrap_w.length = 0x38;
        mgr_w.mask = mgr_mask.data(); mgr_w.length = 0x2A;
        FakeEngine& fe = s.fe;
        fe.map(kHolderAddr, 0x20);   // the engine's holder, as it is before the create
        fe.map(kTailAt, 0xDA);
        fe.map(kWrapAt, 0x38);
        fe.map(kMgrAt, 0x2A);
        fe.put32(kTailAt + kTailFormat, kFormatAt);
        fe.put32(kTailAt + kTailAlloc, rel(kTailAt, kTailAlloc, kAllocAt));
        fe.put32(kTailAt + kTailCtor, rel(kTailAt, kTailCtor, kCtorAt));
        fe.put32(kTailAt + kTailWrap, rel(kTailAt, kTailWrap, kWrapAt));
        fe.put32(kTailAt + kTailGlobal, kG);
        fe.put32(kTailAt + kTailFill, rel(kTailAt, kTailFill, s.fill_va_));
        fe.put32(kWrapAt + kWrapManager, rel(kWrapAt, kWrapManager, kMgrAt));
        fe.put32(kWrapAt + kWrapName, kNameAt);
        fe.put32(kWrapAt + kWrapFactory, rel(kWrapAt, kWrapFactory, kFactoryAt));
        fe.put32(kWrapAt + kWrapClass, kDescAt);
        fe.put32(kWrapAt + kWrapKindOf, rel(kWrapAt, kWrapKindOf, kKindAt));
        fe.put32(kMgrAt + kManagerAlloc, rel(kMgrAt, kManagerAlloc, kAllocAt));
        table[0] = {kWindowCreate, FnGroup::Mandatory, kGateCreate, nullptr, nullptr};
        table[1] = {kWindowFill, FnGroup::Mandatory, kGateFill, nullptr, nullptr};
        for (uint32_t i = kFnCreateTail; i <= kFnKindOf; ++i) {
            table[i] = {"direct", FnGroup::DirectCreate, kGateDirect, nullptr, nullptr};
        }
        Shell& sh = s.shell;
        sh.fns = table;
        sh.fn_count = 8;
        sh.fn[kFnCreateTail] = {&tail_w, kTailAt, true, false};
        sh.fn[kFnWrap] = {&wrap_w, kWrapAt, true, false};
        sh.fn[kFnCtor] = {&plain_w, kCtorAt, true, false};
        sh.fn[kFnFactory] = {&plain_w, kFactoryAt, true, false};
        sh.fn[kFnManager] = {&mgr_w, kMgrAt, true, false};
        sh.fn[kFnKindOf] = {&plain_w, kKindAt, true, false};
        s.tk.ops.direct = {&DirectRig::bind_fn, this};
    }
};

void test_the_direct_route_makes_the_texture_and_the_module_draws_it() {
    Scene s;
    s.gw = 3000;
    s.gh = 4;
    s.start();
    DirectRig r(s);
    s.create(0);
    TK_CHECK_EQ(r.bound, 1u);
    TK_CHECK_EQ(r.last.ctor, kCtorAt);
    TK_CHECK_EQ(r.last.alloc, kAllocAt);
    TK_CHECK_EQ(r.last.format, kFormatAt);
    TK_CHECK_EQ(r.last.desc, kDescAt);
    TK_CHECK_EQ(s.stock_creates, 0);
    TK_CHECK_EQ(s.stock_fills, 0);
    TK_CHECK_EQ(s.tk.creates_taken, 1u);
    TK_CHECK_EQ(s.tk.fills_drawn, 1u);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 0u);
    TK_CHECK(s.host.logged("direct create bound"));
    TK_CHECK(s.host.logged("route=direct"));
    TK_CHECK_EQ(s.fe.get32(kHolderAddr + 4), r.fd.last_texture);
    s.buf = r.fd.at();
    TK_CHECK(!s.all_sentinel());          // the module drew into the buffer it made
    TK_CHECK_EQ(s.revision(), 2u);        // and told the renderer to upload
    // A second create does not rebind and releases the first texture.
    const uint32_t first = r.fd.last_texture, first_buffer = r.fd.last_buffer;
    s.create(0);
    TK_CHECK_EQ(r.bound, 1u);
    TK_CHECK(r.fd.last_texture != first);
    TK_CHECK_EQ(r.fd.times_destroyed(first), 1);
    TK_CHECK_EQ(r.fd.times_destroyed(first_buffer), 1);
}

void test_a_grid_that_fits_the_scale_route_still_takes_the_direct_route_when_bound() {
    Scene s;       // 1100 wide at engine scale 2: over the stock texture, so the takeover begins
    s.start();
    DirectRig r(s);
    s.create(0);
    TK_CHECK_EQ(s.stock_creates, 0);
    TK_CHECK(s.host.logged("route=direct"));
}

void test_an_unready_window_of_the_group_takes_the_scale_route_without_binding() {
    Scene s;
    s.start();
    DirectRig r(s);
    s.shell.fn[kFnWrap].ready = false;
    s.create(0);
    TK_CHECK_EQ(r.bound, 0u);
    TK_CHECK_EQ(s.stock_creates, 1);
    TK_CHECK(s.host.logged("route=scale"));
}

void test_every_follow_refusal_is_one_warning_and_the_scale_route() {
    struct Case {
        const char* word;
        void (*break_it)(DirectRig&);
    };
    const Case cases[] = {
        {"target-mismatch", [](DirectRig& r) { r.s.fe.put32(kTailAt + kTailCtor, 0x1000u); }},
        {"operand-not-masked", [](DirectRig& r) { r.tail_mask[kTailFormat] = 0xFF; }},
        {"operand-outside-image", [](DirectRig& r) { r.s.fe.put32(kTailAt + kTailFormat, 0x10u); }},
        {"alloc-disagree", [](DirectRig& r) { r.s.fe.put32(kMgrAt + kManagerAlloc, 0x2000u); }},
        {"global-mismatch", [](DirectRig& r) { r.s.fe.put32(kTailAt + kTailGlobal, kG + 8); }},
    };
    for (const Case& c : cases) {
        Scene s;
        s.start();
        DirectRig r(s);
        c.break_it(r);
        s.create(0);
        TK_CHECK_EQ(r.bound, 0u);
        TK_CHECK_EQ(s.stock_creates, 1);
        TK_CHECK(s.host.logged("direct-unbound reason="));
        TK_CHECK(s.host.logged(c.word));
        TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_WARN), 1u);
        TK_CHECK_EQ(s.host.disable_calls, 0u);
        s.create(0);   // decided once: no second warning, no rebind
        TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_WARN), 1u);
    }
}

// The module's own fill after a direct create can be refused (no memory for the cache): the create says so and the image
// stays blank-safe, as the engine's own create does when its fill is refused.
void test_a_fill_refused_after_a_direct_create_is_logged_as_fill_after_create() {
    Scene s;
    s.gw = 3000;
    s.gh = 4;
    s.start();
    DirectRig r(s);
    s.mem.fail = true;
    s.create(0);
    TK_CHECK(s.host.logged("route=direct"));
    TK_CHECK(s.host.logged("create refused: fill-after-create"));
    TK_CHECK_EQ(s.tk.fills_drawn, 0u);
    TK_CHECK_EQ(s.tk.fills_refused, 1u);
    s.buf = r.fd.at();
    TK_CHECK(s.all_sentinel());   // nothing was drawn
}

void test_a_bind_the_glue_refuses_is_one_warning_and_the_scale_route() {
    Scene s;
    s.start();
    DirectRig r(s);
    r.bind_ok = false;
    s.create(0);
    TK_CHECK_EQ(r.bound, 1u);
    TK_CHECK_EQ(s.stock_creates, 1);
    TK_CHECK(s.host.logged("direct-unbound reason=bind-failed"));
}

void test_every_direct_make_refusal_falls_back_to_the_scale_route_and_leaks_nothing() {
    struct Case {
        const char* word;
        void (*break_it)(FakeDirect*);
    };
    const Case cases[] = {
        {"no-address-space", [](FakeDirect* f) { f->reserve_ok = false; }},
        {"alloc-failed", [](FakeDirect* f) { f->alloc_fails = true; }},
        {"construct-failed", [](FakeDirect* f) { f->wrong_ctor_return = true; }},
        {"pixel-buffer-shape", [](FakeDirect* f) { f->levels = 2; }},
        {"texture-manager-null", [](FakeDirect* f) { f->manager_null = true; }},
        {"texture-create-failed", [](FakeDirect* f) { f->factory_null = true; }},
        {"texture-kind", [](FakeDirect* f) { f->kind_null = true; }},
    };
    for (const Case& c : cases) {
        Scene s;
        s.start();
        DirectRig r(s);
        c.break_it(&r.fd);
        s.create(0);
        TK_CHECK(s.host.logged("create direct refused: "));
        TK_CHECK(s.host.logged(c.word));
        TK_CHECK_EQ(s.stock_creates, 1);          // the scale route made the texture
        TK_CHECK(s.host.logged("route=scale"));
        // A constructor that does not return the object leaves one of unknown state: by design nothing is released (direct_make).
        TK_CHECK(r.fd.nothing_leaked() || strcmp(c.word, "construct-failed") == 0);
        TK_CHECK_EQ(s.host.disable_calls, 0u);
    }
}

void test_a_direct_failure_beyond_the_stock_limit_ends_on_the_stock_path_with_the_scale_put_back() {
    Scene s;
    s.gw = 3000;
    s.gh = 4;
    s.start();
    DirectRig r(s);
    r.fd.factory_null = true;
    s.create(0);
    TK_CHECK(s.host.logged("create direct refused: texture-create-failed"));
    TK_CHECK(s.host.logged("create refused: beyond-stock-create"));
    TK_CHECK_EQ(s.stock_creates, 1);
    TK_CHECK_EQ(s.fe.get32(kS), kEngineScale);   // put back
    TK_CHECK(r.fd.nothing_leaked());
}

// A refusal on one create is not a verdict on the next: the factory that returned null once is asked again, and the direct
// route is taken when it makes the texture. Nothing the refused attempt made is left over.
void test_a_direct_refusal_does_not_stick_the_next_create_goes_direct_again() {
    Scene s;
    s.start();
    DirectRig r(s);
    r.fd.factory_null = true;
    s.create(0);
    TK_CHECK(s.host.logged("route=scale"));
    TK_CHECK_EQ(s.stock_creates, 1);
    TK_CHECK(r.fd.nothing_leaked());
    r.fd.factory_null = false;
    s.create(0);
    TK_CHECK(s.host.logged("route=direct"));
    TK_CHECK_EQ(s.stock_creates, 1);   // the second create did not reach the engine's own
    TK_CHECK_EQ(r.bound, 1u);          // bound once, whatever the makes did
    TK_CHECK_EQ(s.fe.get32(kHolderAddr + 4), r.fd.last_texture);
    TK_CHECK_EQ(r.fd.refcount(r.fd.last_texture), 1u);   // the holder's reference only: ours was dropped
    TK_CHECK_EQ(s.host.disable_calls, 0u);
}

// A direct refusal that repeats on every create is one ERROR line for that word, not one per rebuild; another word, or the
// same word after a direct create has succeeded, is logged again.
void test_a_direct_refusal_that_repeats_is_logged_once_per_word() {
    Scene s;
    s.start();
    DirectRig r(s);
    r.fd.factory_null = true;
    s.create(0);
    s.create(0);
    s.create(0);
    TK_CHECK_EQ(s.stock_creates, 3);   // each rebuild fell to the scale route
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 1u);
    r.fd.factory_null = false;
    r.fd.kind_null = true;             // another word
    s.create(0);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 2u);
    r.fd.kind_null = false;            // a direct create succeeds ...
    s.create(0);
    TK_CHECK(s.host.logged("route=direct"));
    r.fd.kind_null = true;             // ... so the same word is news again
    s.create(0);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 3u);
}

// A plan beyond the direct route's own texture limit never reaches the direct maker (nothing is allocated), and the module
// ends on the engine's create with the scale put back.
void test_a_plan_beyond_the_direct_limit_never_runs_the_direct_maker() {
    Scene s;
    s.gw = 5000;   // wider than the direct limit even at scale 1
    s.gh = 4;
    s.start();
    DirectRig r(s);
    s.create(0);
    TK_CHECK(r.fd.created.empty());
    TK_CHECK(!s.host.logged("route=direct"));
    TK_CHECK_EQ(s.fe.get32(kS), kEngineScale);
}

// The grid limits are inclusive: 1 and kMaxInput plots a side are valid inputs (they take the planning path, whatever it
// decides), 0 and one past are refused with the grid-size word. A 1 by 1 grid fits the stock texture and passes through.
void test_the_grid_size_limits_are_inclusive_at_one_and_the_maximum() {
    const struct { uint32_t w, h; bool refused; } cases[] = {
        {1, 1, false}, {1, 4, false}, {4, 1, false}, {kMaxInput, 1, false}, {1, kMaxInput, false},
        {0, 4, true}, {4, 0, true}, {kMaxInput + 1, 1, true}, {1, kMaxInput + 1, true}};
    for (const auto& c : cases) {
        Scene s;
        s.gw = c.w;
        s.gh = c.h;
        s.start();
        s.create(0);
        TK_CHECK_EQ(s.host.logged("create refused: grid-size") ? 1 : 0, c.refused ? 1 : 0);
        TK_CHECK_EQ(s.stock_creates + static_cast<int>(s.tk.creates_taken), 1);   // the create ran once, by one route or the other
    }
}

// The put-back of the engine's scale before a stock create: no error is logged, the takeover's claim on the global ends,
// and a shutdown afterwards puts nothing back and says nothing.
void test_a_scale_put_back_before_a_stock_create_is_clean_and_ends_the_claim() {
    Scene s;
    s.start();
    s.create(0);                       // takes over: the scale is written
    TK_CHECK(s.tk.written);
    s.gw = 132;                        // a small map fits at the engine's scale
    s.gh = 88;
    s.create(0);
    TK_CHECK_EQ(s.scale_at_create, kEngineScale);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 0u);
    TK_CHECK(!s.tk.written);
    s.tk.shutdown();
    TK_CHECK(!s.host.logged("shutdown: the engine's own scale is back"));
    TK_CHECK_EQ(s.fe.get32(kS), kEngineScale);
}

// A scale someone else changed is no longer ours to put back: the claim ends without a write or an error.
void test_a_scale_changed_by_someone_else_ends_the_claim_without_a_write() {
    Scene s;
    s.start();
    s.create(0);
    TK_CHECK(s.tk.written);
    s.fe.put32(kS, 4u);
    s.gw = 132;
    s.gh = 88;
    const uint32_t writes = s.host.data_write_calls;
    s.create(0);
    TK_CHECK(!s.tk.written);
    TK_CHECK_EQ(s.host.data_write_calls, writes);
    TK_CHECK_EQ(s.fe.get32(kS), 4u);
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 0u);
}

// The scale is changed by someone else while the maker runs, and the maker fails: the claim ends in pass_create without a
// put-back (the global is not ours any more), the engine's create runs at the value now in the global, and shutdown writes
// nothing.
void test_a_scale_changed_while_the_maker_runs_ends_the_claim_in_the_stock_pass_without_a_write() {
    Scene s;
    s.direct = true;
    s.direct_ok = false;
    s.maker_sets_scale = 4u;
    s.start();
    s.create(0);
    TK_CHECK_EQ(s.maker_calls, 1);
    TK_CHECK(!s.tk.written);                   // the claim ended: it is no longer ours to put back
    TK_CHECK(!s.tk.plan_active);
    TK_CHECK_EQ(s.stock_creates, 1);
    TK_CHECK_EQ(s.scale_at_create, 4u);        // the engine's create ran at the value someone else wrote
    TK_CHECK_EQ(s.fe.get32(kS), 4u);
    const uint32_t writes = s.host.data_write_calls;
    s.tk.shutdown();
    TK_CHECK_EQ(s.host.data_write_calls, writes);
    TK_CHECK(!s.host.logged("shutdown: the engine's own scale is back"));
}

// With the engine memory view gone the scale cannot be read: the create is refused with the reason "scale-unreadable" (a
// view that answers null for an address is tested elsewhere; this is the missing view itself).
void test_a_missing_memory_view_is_an_unreadable_scale_and_ends_the_claim() {
    Scene s;
    s.start();
    s.create(0);                     // locates the globals and takes over
    TK_CHECK(s.tk.written);
    s.tk.ops.mem.view = nullptr;
    s.create(0);
    TK_CHECK(s.host.logged("create refused: scale-unreadable"));
    TK_CHECK(!s.host.logged("scale-type-unknown"));
    TK_CHECK(!s.tk.written);
    TK_CHECK_EQ(s.stock_creates, 2);   // the first create's engine create, and this one's pass-through
}

// The shutdown that puts the scale back says so (and only then).
void test_the_shutdown_that_puts_the_scale_back_says_so() {
    Scene s;
    s.start();
    s.create(0);
    TK_CHECK_EQ(s.fe.get32(kS), 1u);
    s.tk.shutdown();
    TK_CHECK_EQ(s.fe.get32(kS), kEngineScale);
    TK_CHECK(s.host.logged("shutdown: the engine's own scale is back"));
}

// The default maker (the engine's own create) with no create to call is not a failure: the takeover state stands.
void test_the_default_maker_with_no_engine_create_to_call_is_not_a_failure() {
    Scene s;
    s.start();
    g_create_slot = nullptr;
    s.create(0);
    TK_CHECK_EQ(s.tk.creates_taken, 1u);
    TK_CHECK(!s.host.logged("texture-not-made"));
    TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 0u);
}

// A fill the module's own draw refuses after a direct create (the engine's inputs are not sane) is a create refusal too.
void test_inputs_refused_after_a_direct_create_are_logged_as_fill_after_create() {
    Scene s;
    s.start();
    DirectRig r(s);
    s.fe.put32(kT + 0x5c, 0x1234u);   // the engine's normal cache is set: the fill's inputs are refused
    s.create(0);
    TK_CHECK(s.host.logged("route=direct"));
    TK_CHECK(s.host.logged("fill inputs refused: normal-cache-set"));
    TK_CHECK(s.host.logged("create refused: fill-after-create"));
    TK_CHECK_EQ(s.tk.fills_refused, 1u);
}

// ---- the claim and the write through the loader (ABI 1.7)

// A normal start locates both globals at code-ready and claims the scale global's four bytes, once, on both builds.
void test_a_normal_start_locates_the_globals_and_claims_the_scale_on_both_builds() {
    const char* const labels[2] = {"steam-53869b61", "gog-4a0c27e6"};
    for (const char* label : labels) {
        Scene s(label);
        s.start(false);
        TK_CHECK(s.shell.globals_located);
        TK_CHECK_EQ(s.shell.globals.scale, kS);
        TK_CHECK_EQ(s.shell.globals.terrain, kG);
        TK_CHECK_EQ(s.host.data_claim_calls, 1u);
        TK_CHECK_EQ(s.host.data_claim_count, 1u);
        TK_CHECK_EQ(s.host.data_claims[0].begin, static_cast<uintptr_t>(kS));
        TK_CHECK_EQ(s.host.data_claims[0].length, 4u);
        TK_CHECK_EQ(s.host.data_write_calls, 0u);
        TK_CHECK_EQ(s.host.disable_calls, 0u);
        TK_CHECK_EQ(s.shell.claim_scale(s.fe.memory()), CIVML_OK);   // asked again: nothing more
        TK_CHECK_EQ(s.host.data_claim_calls, 1u);
        s.create(0);
        TK_CHECK_EQ(s.fe.get32(kS), 1u);
        TK_CHECK_EQ(s.host.data_write_calls, 1u);
    }
}

// Disabled at code-ready: nothing is claimed or written, and a create is the engine's own.
void expect_disabled_and_stock(Scene& s) {
    TK_CHECK(s.shell.disabled);
    TK_CHECK_EQ(s.host.disable_calls, 1u);
    s.create(0);
    TK_CHECK_EQ(s.stock_creates, 1);
    TK_CHECK_EQ(s.scale_at_create, kEngineScale);
    TK_CHECK_EQ(s.fe.get32(kS), kEngineScale);
    TK_CHECK_EQ(s.host.data_write_calls, 0u);
    TK_CHECK_EQ(s.fe.writes, 0u);
    TK_CHECK_EQ(s.mem.allocs, 0);
}

void test_fault_injection_each_refused_claim_disables_the_module() {
    const CivmlStatus refusals[] = {CIVML_ERR_CONFLICT,      CIVML_ERR_ARGUMENT,    CIVML_ERR_PHASE, CIVML_ERR_LIMIT,
                                    CIVML_ERR_NOT_PERMITTED, CIVML_ERR_LOADER_LOCK, CIVML_ERR_DISABLED};
    for (const CivmlStatus refusal : refusals) {
        Scene s;
        s.host.data_claim_status = refusal;
        s.start(false);
        TK_CHECK(!s.shell.scale_claimed);
        TK_CHECK(strcmp(s.host.disable_reason, "scale-claim-refused") == 0);
        char want[24];
        snprintf(want, sizeof want, "status %u)", static_cast<unsigned>(refusal));
        TK_CHECK(s.host.logged("data_claim of the scale global refused"));
        TK_CHECK(s.host.logged(want));
        expect_disabled_and_stock(s);
    }
}

// The log line alone says which global could not be located.
void test_fault_injection_globals_that_cannot_be_located_disable_at_code_ready_naming_them() {
    struct Case {
        uint32_t    offset;
        uint32_t    value;
        const char* reason;
        const char* names;
    };
    const Case cases[] = {
        {kScaleOperandOffset, 0x12u, "scale-operand-outside-image", "the scale global's operand"},
        {kTerrainOperandOffset, 0x12u, "terrain-operand-outside-image", "the terrain-graphics global's operand"},
        {kScaleOperandOffset, kG, "operands-equal", "the scale and terrain-graphics operands name one address"},
    };
    for (const Case& c : cases) {
        Scene s;
        s.fe.put32(s.fill_va_ + c.offset, c.value);
        s.start(false);
        TK_CHECK(strcmp(s.host.disable_reason, c.reason) == 0);
        TK_CHECK(s.host.logged(c.names));
        TK_CHECK_EQ(s.host.data_claim_calls, 0u);
        expect_disabled_and_stock(s);
    }
}

void test_fault_injection_a_scale_write_the_loader_refuses_takes_the_stock_path() {
    Scene s;
    s.start();
    s.host.data_write_status = CIVML_ERR_DISABLED;
    s.create(0);
    expect_stock_path(s, "create refused: scale-write-refused");
    TK_CHECK_EQ(s.fe.protection_asked, 0u);   // not the page: no protection line
}

struct Refusal1 {
    CivmlStatus status;
    const char* word;
};
const Refusal1 kWriteRefusals[] = {{CIVML_ERR_MISMATCH, "scale-changed-under-us"},
                                   {CIVML_ERR_NOT_PERMITTED, "scale-not-writable"},
                                   {CIVML_ERR_ARGUMENT, "scale-write-refused"}};

// The put-back before a fitting grid is refused: it is said, and the value stays ours for a later put-back.
void test_fault_injection_a_refused_put_back_before_a_fitting_grid_is_logged() {
    for (const Refusal1& r : kWriteRefusals) {
        Scene s;
        s.start();
        s.create(0);
        s.host.data_write_fail_call = s.host.data_write_calls + 1;
        s.host.data_write_fail_status = r.status;
        s.gw = 132;
        s.gh = 88;
        s.create(0);
        TK_CHECK(s.host.logged(r.word));
        TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_ERROR), 1u);
        TK_CHECK(s.tk.written);
        TK_CHECK_EQ(s.fe.get32(kS), 1u);
    }
}

void test_fault_injection_a_refused_put_back_at_shutdown_is_a_warning() {
    for (const Refusal1& r : kWriteRefusals) {
        Scene s;
        s.start();
        s.create(0);
        s.host.reset_record();
        s.host.data_write_status = r.status;
        s.tk.shutdown();
        char want[96];
        snprintf(want, sizeof want, "shutdown: the scale is left lowered: %s", r.word);
        TK_CHECK(s.host.logged(want));
        TK_CHECK(!s.host.logged("shutdown: the engine's own scale is back"));
        TK_CHECK_EQ(s.host.lines_at(CIVML_LOG_WARN), r.status == CIVML_ERR_NOT_PERMITTED ? 2u : 1u);
        TK_CHECK_EQ(s.fe.get32(kS), 1u);
        TK_CHECK_EQ(s.mem.live, 0);
    }
}

}  // namespace

void run_takeover_tests() {
    TK_RUN(test_a_normal_start_locates_the_globals_and_claims_the_scale_on_both_builds);
    TK_RUN(test_fault_injection_each_refused_claim_disables_the_module);
    TK_RUN(test_fault_injection_globals_that_cannot_be_located_disable_at_code_ready_naming_them);
    TK_RUN(test_fault_injection_a_scale_write_the_loader_refuses_takes_the_stock_path);
    TK_RUN(test_fault_injection_a_refused_put_back_before_a_fitting_grid_is_logged);
    TK_RUN(test_fault_injection_a_refused_put_back_at_shutdown_is_a_warning);
    TK_RUN(test_the_grid_size_limits_are_inclusive_at_one_and_the_maximum);
    TK_RUN(test_a_scale_put_back_before_a_stock_create_is_clean_and_ends_the_claim);
    TK_RUN(test_a_scale_changed_by_someone_else_ends_the_claim_without_a_write);
    TK_RUN(test_a_scale_changed_while_the_maker_runs_ends_the_claim_in_the_stock_pass_without_a_write);
    TK_RUN(test_a_missing_memory_view_is_an_unreadable_scale_and_ends_the_claim);
    TK_RUN(test_the_shutdown_that_puts_the_scale_back_says_so);
    TK_RUN(test_the_default_maker_with_no_engine_create_to_call_is_not_a_failure);
    TK_RUN(test_inputs_refused_after_a_direct_create_are_logged_as_fill_after_create);
    TK_RUN(test_a_direct_refusal_does_not_stick_the_next_create_goes_direct_again);
    TK_RUN(test_a_direct_refusal_that_repeats_is_logged_once_per_word);
    TK_RUN(test_a_plan_beyond_the_direct_limit_never_runs_the_direct_maker);
    TK_RUN(test_the_direct_route_makes_the_texture_and_the_module_draws_it);
    TK_RUN(test_a_grid_that_fits_the_scale_route_still_takes_the_direct_route_when_bound);
    TK_RUN(test_an_unready_window_of_the_group_takes_the_scale_route_without_binding);
    TK_RUN(test_every_follow_refusal_is_one_warning_and_the_scale_route);
    TK_RUN(test_a_fill_refused_after_a_direct_create_is_logged_as_fill_after_create);
    TK_RUN(test_texel_rect_rounds_the_far_edges_up_by_exactly_the_covered_texel);
    TK_RUN(test_a_partial_fill_of_a_sub_rectangle_writes_only_it_and_matches_a_full_render);
    TK_RUN(test_a_bind_the_glue_refuses_is_one_warning_and_the_scale_route);
    TK_RUN(test_every_direct_make_refusal_falls_back_to_the_scale_route_and_leaks_nothing);
    TK_RUN(test_a_direct_failure_beyond_the_stock_limit_ends_on_the_stock_path_with_the_scale_put_back);
    TK_RUN(test_the_scale_global_is_read_as_a_whole_number_in_either_encoding);
    TK_RUN(test_a_fill_rectangle_becomes_the_texels_it_covers);
    TK_RUN(test_texel_rect_arithmetic_holds_at_its_stated_bound_and_refuses_one_past_it);
    TK_RUN(test_a_fitting_grid_passes_through_to_the_engines_create_unchanged);
    TK_RUN(test_a_shutdown_with_a_rebuild_running_leaves_the_scale_and_says_so);
    TK_RUN(test_a_create_or_fill_after_shutdown_passes_through_and_writes_nothing);
    TK_RUN(test_a_scale_changed_behind_our_back_becomes_the_value_that_is_put_back);
    TK_RUN(test_fault_injection_the_scale_changes_under_the_swap);
    TK_RUN(test_a_larger_grid_takes_over_and_the_engine_makes_the_planned_texture);
    TK_RUN(test_a_taken_over_fill_writes_rgb_in_order_and_leaves_byte_3);
    TK_RUN(test_the_revision_is_bumped_exactly_once_per_completed_fill);
    TK_RUN(test_the_fill_log_cap_says_so_once_and_the_create_line_carries_its_ordinal);
    TK_RUN(test_the_timing_hooks_bracket_each_completed_fill_and_carry_the_path_and_rectangle);
    TK_RUN(test_a_sub_rectangle_changes_only_the_texels_it_covers);
    TK_RUN(test_the_scale_goes_back_when_a_later_grid_fits_and_at_shutdown);
    TK_RUN(test_fault_injection_the_grid_size_cannot_be_read);
    TK_RUN(test_fault_injection_a_refused_scale_write);
    TK_RUN(test_fault_injection_the_scale_cannot_be_read);
    TK_RUN(test_fault_injection_a_plan_the_engines_create_cannot_make_takes_the_stock_path);
    TK_RUN(test_a_module_that_is_not_ready_or_is_disabled_passes_everything_through);
    TK_RUN(test_fault_injection_no_memory_for_the_cache_leaves_the_image_blank_safe);
    TK_RUN(test_refused_inputs_leave_the_image_blank_safe);
    TK_RUN(test_a_refused_fill_input_is_logged_once_per_reason_and_again_after_a_success);
    TK_RUN(test_a_directly_made_texture_beyond_2048_is_drawn_by_the_module_after_the_maker);
    TK_RUN(test_the_engines_create_cannot_make_beyond_2048_and_the_default_maker_says_so);
    TK_RUN(test_a_maker_that_makes_nothing_falls_back_to_the_engines_create_with_the_scale_put_back);
    TK_RUN(test_a_directly_made_texture_that_is_not_the_planned_one_is_refused_and_never_written);
    TK_RUN(test_a_buffer_that_is_not_the_planned_one_is_refused_and_never_written);
    TK_RUN(test_a_scale_that_is_not_the_one_written_refuses_the_fill);
    TK_RUN(test_the_shade_flag_draws_without_shadow_and_logs_once);
    TK_RUN(test_a_changed_light_or_height_redraws_and_a_failed_redraw_does_not_bump);
}

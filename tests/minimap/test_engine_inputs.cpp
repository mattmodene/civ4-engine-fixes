// tests/minimap/test_engine_inputs.cpp
//
// Purpose: native tests (host compiler, ASan and UBSan) of how the minimap module reads the engine's inputs
//          (modules/minimap/core/engine_inputs.h, and Shell::read_inputs in shell.h), against a fake engine
//          memory image (tests/minimap/fake_engine.h): the two globals found through the masked operands of the
//          published fill window, for both published builds, from the REAL compiled-in windows (the table the
//          DLL links) and synthetic code bytes; an operand outside the image refused; a fully valid image
//          read whole; and every structural check of FIX-001 Recommended Design part 4 giving its own refusal
//          word, with the output untouched, the engine's memory unchanged and, at the shell, one ERROR line and
//          no hook. No engine byte is used: the "code" is a repeating filler with the two operands written in,
//          and the operand values are the two builds' documented global addresses, which are data addresses,
//          not code.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include <vector>

#include "vendor/loader/lib/sigtable/sigtable.h"
#include "modules/minimap/core/engine_inputs.h"
#include "modules/minimap/core/shell.h"
#include "tests/fixkit/fakehost.h"
#include "tests/minimap/fake_engine.h"
#include "tests/minimap/suite.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef;
using namespace civ4cef::minimap;
using fakeeng::FakeEngine;

namespace {

// ---- the two published builds: where the exe sits and where its two globals are (docs/minimap-engine-findings.md,
// "Per-build facts"; data addresses, not code)

struct Build {
    const char* label;
    uint32_t    image_size;
    uint32_t    fill_rva;
    uint32_t    terrain_global;  // G
    uint32_t    scale_global;    // S
};
constexpr uint32_t kImageBase = 0x400000u;
const Build kBuilds[2] = {
    {"steam-53869b61", 0xc15000u, 0x79f50u, 0xc2a334u, 0xc2a39cu},
    {"gog-4a0c27e6", 0xc0a000u, 0x79bb0u, 0xc8733cu, 0xc873a4u},
};

// Heap addresses of the fake objects, outside the image.
constexpr uint32_t kP = 0x02000000u, kHolder = 0x02001000u, kT = 0x02002000u, kNode = 0x02003000u,
                   kLightHolder = 0x02004000u, kLight = 0x02005000u, kHeights = 0x02010000u;
constexpr uint32_t kA = 17, kB = 13;

// Field offsets of the engine objects, as engine_inputs.h states them. Written out here on purpose: a changed
// offset in the unit must fail these tests, not follow them.
constexpr uint32_t kHolderOff = 0x8c, kTerrainOff = 0x4, kLightHolderOff = 0xac, kCellXOff = 0x44, kCellYOff = 0x48,
                   kHscaleOff = 0x4c, kAOff = 0x50, kBOff = 0x54, kHeightsOff = 0x58, kCacheOff = 0x5c, kNodeOff = 0x0,
                   kOriginXOff = 0x88, kOriginYOff = 0x8c, kAmbOff = 0xe0, kDifOff = 0xec, kDirOff = 0x108;

// The fill window's bytes as a fixture has them: a repeating filler with the two operands written in.
void write_window(FakeEngine* fe, const CivmlWindow& w, uint32_t va, uint32_t terrain, uint32_t scale) {
    fe->map(va, w.length);
    uint8_t* p = fe->at(va, w.length);
    for (uint32_t i = 0; i < w.length; ++i) {
        p[i] = static_cast<uint8_t>((i * 7u + 3u) & 0xFFu);
    }
    fe->put32(va + kTerrainOperandOffset, terrain);
    fe->put32(va + kScaleOperandOffset, scale);
}

// A complete fake engine for one build: the window, the globals page, and a valid object graph.
struct World {
    FakeEngine fe;
    Build      b;
    uint32_t   fill_va;
    const CivmlWindow* window;
    std::vector<uint8_t> heights;

    explicit World(const Build& build) : fe(), b(build), fill_va(kImageBase + build.fill_rva), window(nullptr), heights() {
        window = civml_sig_find(b.label, "minimap-fill");
        TK_CHECK(window != nullptr);
        write_window(&fe, *window, fill_va, b.terrain_global, b.scale_global);
        const uint32_t page = b.terrain_global & ~0xFFFu;
        fe.map(page, 0x1000);
        fe.put32(b.terrain_global, kP);
        fe.put32(b.scale_global, 10u);
        fe.map(kP, 0x100);
        fe.map(kHolder, 0x20);
        fe.map(kT, 0x100);
        fe.map(kNode, 0x100);
        fe.map(kLightHolder, 0x10);
        fe.map(kLight, 0x200);
        fe.put32(kP + kHolderOff, kHolder);
        fe.put32(kHolder + kTerrainOff, kT);
        fe.put32(kP + kLightHolderOff, kLightHolder);
        fe.put32(kLightHolder, kLight);
        fe.putf(kT + kCellXOff, 11.25f);
        fe.putf(kT + kCellYOff, 11.25f);
        fe.putf(kT + kHscaleOff, 1.0f);
        fe.put32(kT + kAOff, kA);
        fe.put32(kT + kBOff, kB);
        heights.resize(static_cast<size_t>(kA) * kB);
        for (size_t i = 0; i < heights.size(); ++i) {
            heights[i] = static_cast<uint8_t>((i * 37u) & 0xFFu);
        }
        fe.map(kHeights, kA * kB);
        fe.put_bytes(kHeights, heights.data(), kA * kB);
        fe.put32(kT + kHeightsOff, kHeights);
        fe.put32(kT + kCacheOff, 0);
        fe.put32(kT + kNodeOff, kNode);
        fe.putf(kNode + kOriginXOff, -90.0f);   // (A - 1) * cell / 2 to the west
        fe.putf(kNode + kOriginYOff, 67.5f);    // (B - 1) * cell / 2 to the north
        const float amb[3] = {0.3f, 0.3f, 0.3f}, dif[3] = {0.95f, 0.95f, 0.95f}, dir[3] = {-0.567f, 0.434f, -0.7f};
        for (unsigned k = 0; k < 3; ++k) {
            fe.putf(kLight + kAmbOff + 4 * k, amb[k]);
            fe.putf(kLight + kDifOff + 4 * k, dif[k]);
            fe.putf(kLight + kDirOff + 4 * k, dir[k]);
        }
    }
    ImageRange image() const { return ImageRange{kImageBase, b.image_size}; }
    Globals    globals() const { return Globals{b.terrain_global, b.scale_global}; }
};

const uint8_t kPoison[sizeof(EngineInputs)] = {};

EngineInputs sentinel() {
    EngineInputs s;
    memset(&s, 0xA7, sizeof s);
    return s;
}

bool same_bytes(const EngineInputs& a, const EngineInputs& b) {
    return memcmp(&a, &b, sizeof a) == 0;
}

// ---- finding the globals

void test_the_same_global_is_found_from_the_window_of_each_published_build() {
    const CivmlWindow* steam = civml_sig_find(kBuilds[0].label, "minimap-fill");
    const CivmlWindow* gog = civml_sig_find(kBuilds[1].label, "minimap-fill");
    TK_CHECK(steam != nullptr && gog != nullptr);
    // One function, one window: the same mask and hash in both builds, so the operand positions are the same.
    TK_CHECK_EQ(steam->length, gog->length);
    TK_CHECK(memcmp(steam->mask, gog->mask, steam->length) == 0);
    TK_CHECK(memcmp(steam->sha256, gog->sha256, sizeof steam->sha256) == 0);
    TK_CHECK(steam->rva != gog->rva);
    for (const Build& b : kBuilds) {
        World w(b);
        Globals got = {0, 0};
        TK_CHECK(locate_globals(w.fe.memory(), *w.window, w.fill_va, w.image(), &got) == InputRefusal::None);
        TK_CHECK_EQ(got.terrain, b.terrain_global);
        TK_CHECK_EQ(got.scale, b.scale_global);
    }
    // The address is read from the bytes, not remembered: another value in the operand is another global.
    World w(kBuilds[1]);
    w.fe.put32(w.fill_va + kTerrainOperandOffset, 0xc87400u);
    Globals got = {0, 0};
    TK_CHECK(locate_globals(w.fe.memory(), *w.window, w.fill_va, w.image(), &got) == InputRefusal::None);
    TK_CHECK_EQ(got.terrain, 0xc87400u);
    TK_CHECK_EQ(got.scale, kBuilds[1].scale_global);
}

// The two operand positions are wildcards in both published masks: the check that reads them is not vacuous.
void test_both_operands_are_wildcard_runs_of_the_published_mask() {
    for (const Build& b : kBuilds) {
        const CivmlWindow* w = civml_sig_find(b.label, "minimap-fill");
        TK_CHECK(w != nullptr && w->length >= kTerrainOperandOffset + 4);
        for (uint32_t k = 0; k < 4; ++k) {
            TK_CHECK_EQ(w->mask[kScaleOperandOffset + k], 0u);
            TK_CHECK_EQ(w->mask[kTerrainOperandOffset + k], 0u);
        }
    }
}

void test_an_operand_outside_the_image_is_refused() {
    for (const Build& b : kBuilds) {
        const uint32_t end = kImageBase + b.image_size;
        const uint32_t outside[] = {0u, 1u, kImageBase - 1, end - 3, end, end + 4, 0xFFFFFFFFu, 0xFFFFFFFCu};
        for (uint32_t v : outside) {
            World w(b);
            w.fe.put32(w.fill_va + kTerrainOperandOffset, v);
            Globals got = {7, 7};
            TK_CHECK(locate_globals(w.fe.memory(), *w.window, w.fill_va, w.image(), &got) ==
                     InputRefusal::TerrainOperandOutsideImage);
            TK_CHECK(got.terrain == 7u && got.scale == 7u);   // untouched
            World s(b);
            s.fe.put32(s.fill_va + kScaleOperandOffset, v);
            TK_CHECK(locate_globals(s.fe.memory(), *s.window, s.fill_va, s.image(), &got) ==
                     InputRefusal::ScaleOperandOutsideImage);
            TK_CHECK(got.terrain == 7u && got.scale == 7u);
        }
        // The edges that are inside: the first word and the last whole word of the image.
        World w(b);
        w.fe.put32(w.fill_va + kTerrainOperandOffset, kImageBase);
        w.fe.put32(w.fill_va + kScaleOperandOffset, end - 4);
        Globals got = {0, 0};
        TK_CHECK(locate_globals(w.fe.memory(), *w.window, w.fill_va, w.image(), &got) == InputRefusal::None);
        // No image at all (the loader reported none) refuses every operand.
        World n(b);
        TK_CHECK(locate_globals(n.fe.memory(), *n.window, n.fill_va, ImageRange{0, 0}, &got) ==
                 InputRefusal::TerrainOperandOutsideImage);
    }
}

void test_the_other_ways_a_window_can_fail_to_give_its_globals() {
    World w(kBuilds[1]);
    Globals got = {7, 7};
    // No address for the window, and no view.
    TK_CHECK(locate_globals(w.fe.memory(), *w.window, 0, w.image(), &got) == InputRefusal::NoWindow);
    TK_CHECK(locate_globals(EngineMemory{nullptr, nullptr}, *w.window, w.fill_va, w.image(), &got) ==
             InputRefusal::NoWindow);
    TK_CHECK(locate_globals(w.fe.memory(), *w.window, w.fill_va, w.image(), nullptr) == InputRefusal::NoWindow);
    // The window's own bytes are not mapped.
    TK_CHECK(locate_globals(w.fe.memory(), *w.window, w.fill_va + 0x100000u, w.image(), &got) ==
             InputRefusal::WindowUnreadable);
    // A window that ends before the later operand does, or has no mask.
    CivmlWindow shorter = *w.window;
    shorter.length = kTerrainOperandOffset + 3;
    TK_CHECK(locate_globals(w.fe.memory(), shorter, w.fill_va, w.image(), &got) == InputRefusal::WindowTooShort);
    CivmlWindow nomask = *w.window;
    nomask.mask = nullptr;
    TK_CHECK(locate_globals(w.fe.memory(), nomask, w.fill_va, w.image(), &got) == InputRefusal::WindowTooShort);
    // An operand whose mask byte is not a wildcard is code the loader verified, not an address: refused, for each
    // operand and for each of its four bytes.
    for (uint32_t off : {kScaleOperandOffset, kTerrainOperandOffset}) {
        for (uint32_t k = 0; k < 4; ++k) {
            std::vector<uint8_t> mask(w.window->mask, w.window->mask + w.window->length);
            mask[off + k] = 0xFF;
            CivmlWindow m = *w.window;
            m.mask = mask.data();
            TK_CHECK(locate_globals(w.fe.memory(), m, w.fill_va, w.image(), &got) == InputRefusal::OperandNotMasked);
        }
    }
    // The two operands are two globals.
    w.fe.put32(w.fill_va + kScaleOperandOffset, kBuilds[1].terrain_global);
    TK_CHECK(locate_globals(w.fe.memory(), *w.window, w.fill_va, w.image(), &got) == InputRefusal::OperandsEqual);
    TK_CHECK(got.terrain == 7u && got.scale == 7u);
}

// ---- reading the inputs

void test_a_fully_valid_image_is_read_whole() {
    for (const Build& b : kBuilds) {
        World w(b);
        EngineInputs in = sentinel();
        const uint64_t before = w.fe.fingerprint();
        TK_CHECK(read_engine_inputs(w.fe.memory(), w.globals(), &in) == InputRefusal::None);
        TK_CHECK_EQ(in.geometry.a, kA);
        TK_CHECK_EQ(in.geometry.b, kB);
        TK_CHECK(in.geometry.cell_x == 11.25f && in.geometry.cell_y == 11.25f && in.geometry.height_scale == 1.0f);
        TK_CHECK(in.geometry.origin_x == -90.0f && in.geometry.origin_y == 67.5f);
        TK_CHECK(in.light.ambient[0] == 0.3f && in.light.diffuse[2] == 0.95f);
        TK_CHECK(in.light.direction[0] == -0.567f && in.light.direction[1] == 0.434f && in.light.direction[2] == -0.7f);
        TK_CHECK_EQ(in.scale_bits, 10u);
        TK_CHECK(in.heights != nullptr && memcmp(in.heights, w.heights.data(), w.heights.size()) == 0);
        TK_CHECK(check_inputs(in.geometry, in.light) == Refusal::None);
        TK_CHECK(w.fe.fingerprint() == before);   // reads only: the engine's memory is as it was
    }
}

// One structural check broken at a time. `expect` is the refusal word it must give; every reason the unit has
// is covered once here or in the tests above (the last test counts them).
struct Case {
    InputRefusal expect;
    void (*break_it)(World&, Globals*);
};

void put_unmapped(World& w, uint32_t address, uint32_t value) {
    TK_CHECK(w.fe.put32(address, value));
}
constexpr uint32_t kUnmapped = 0x07000000u;

const Case kCases[] = {
    {InputRefusal::GlobalUnreadable, [](World&, Globals* g) { g->terrain = kUnmapped; }},
    {InputRefusal::GraphicsNull, [](World& w, Globals*) { put_unmapped(w, w.b.terrain_global, 0); }},
    {InputRefusal::HolderUnreadable, [](World& w, Globals*) { put_unmapped(w, w.b.terrain_global, kUnmapped); }},
    {InputRefusal::HolderNull, [](World& w, Globals*) { put_unmapped(w, kP + kHolderOff, 0); }},
    {InputRefusal::TerrainUnreadable, [](World& w, Globals*) { put_unmapped(w, kP + kHolderOff, kUnmapped); }},
    {InputRefusal::TerrainUnreadable, [](World& w, Globals*) { put_unmapped(w, kHolder + kTerrainOff, kUnmapped); }},
    {InputRefusal::TerrainNull, [](World& w, Globals*) { put_unmapped(w, kHolder + kTerrainOff, 0); }},
    {InputRefusal::NodeUnreadable, [](World& w, Globals*) { put_unmapped(w, kT + kNodeOff, kUnmapped); }},
    {InputRefusal::NodeNull, [](World& w, Globals*) { put_unmapped(w, kT + kNodeOff, 0); }},
    {InputRefusal::LightHolderUnreadable, [](World& w, Globals*) { w.fe.resize(kP, kLightHolderOff); }},
    {InputRefusal::LightHolderNull, [](World& w, Globals*) { put_unmapped(w, kP + kLightHolderOff, 0); }},
    {InputRefusal::LightUnreadable, [](World& w, Globals*) { put_unmapped(w, kLightHolder, kUnmapped); }},
    {InputRefusal::LightNull, [](World& w, Globals*) { put_unmapped(w, kLightHolder, 0); }},
    {InputRefusal::ScaleUnreadable, [](World&, Globals* g) { g->scale = kUnmapped; }},
    {InputRefusal::HeightsNull, [](World& w, Globals*) { put_unmapped(w, kT + kHeightsOff, 0); }},
    {InputRefusal::NormalCacheSet, [](World& w, Globals*) { put_unmapped(w, kT + kCacheOff, kHeights); }},
    {InputRefusal::VertexCount, [](World& w, Globals*) { put_unmapped(w, kT + kAOff, 1); }},
    {InputRefusal::VertexCount, [](World& w, Globals*) { put_unmapped(w, kT + kBOff, 8193); }},
    {InputRefusal::CellSize, [](World& w, Globals*) { w.fe.putf(kT + kCellXOff, 0.0f); }},
    {InputRefusal::CellSize, [](World& w, Globals*) { w.fe.putf(kT + kCellYOff, -1.0f); }},
    {InputRefusal::CellSize, [](World& w, Globals*) { w.fe.put32(kT + kCellXOff, 0x7FC00000u); }},   // NaN
    {InputRefusal::HeightScale, [](World& w, Globals*) { w.fe.putf(kT + kHscaleOff, 0.0f); }},
    {InputRefusal::HeightScale, [](World& w, Globals*) { w.fe.put32(kT + kHscaleOff, 0x7F800000u); }},   // infinity
    {InputRefusal::Origin, [](World& w, Globals*) { w.fe.putf(kNode + kOriginXOff, 90.0f); }},   // the east edge
    {InputRefusal::Origin, [](World& w, Globals*) { w.fe.putf(kNode + kOriginYOff, -67.5f); }},  // the south edge
    {InputRefusal::Light, [](World& w, Globals*) { w.fe.put32(kLight + kAmbOff, 0x7FC00000u); }},
    {InputRefusal::Light, [](World& w, Globals*) { w.fe.put32(kLight + kDifOff + 8, 0xFF800000u); }},
    {InputRefusal::SunDirection, [](World& w, Globals*) { w.fe.putf(kLight + kDirOff + 8, -3.0f); }},
    {InputRefusal::SunDirection, [](World& w, Globals*) {
         w.fe.putf(kLight + kDirOff, 0.0f);
         w.fe.putf(kLight + kDirOff + 4, 0.0f);
         w.fe.putf(kLight + kDirOff + 8, 0.0f);
     }},
    {InputRefusal::HeightsUnreadable, [](World& w, Globals*) { w.fe.resize(kHeights, kA * kB - 1); }},
    {InputRefusal::HeightsUnreadable, [](World& w, Globals*) { put_unmapped(w, kT + kHeightsOff, kUnmapped); }},
};

void test_every_structural_check_is_its_own_refusal_and_leaves_nothing_behind() {
    bool seen[64] = {};
    for (const Case& c : kCases) {
        for (const Build& b : kBuilds) {
            World w(b);
            Globals g = w.globals();
            c.break_it(w, &g);
            const uint64_t before = w.fe.fingerprint();
            EngineInputs out = sentinel();
            const InputRefusal got = read_engine_inputs(w.fe.memory(), g, &out);
            TK_CHECK(got == c.expect);
            if (got != c.expect) {
                printf("  case expected %s, got %s\n", input_refusal_word(c.expect), input_refusal_word(got));
            }
            TK_CHECK(same_bytes(out, sentinel()));   // no partial answer
            TK_CHECK(w.fe.fingerprint() == before);  // and nothing written to the engine
        }
        seen[static_cast<uint32_t>(c.expect)] = true;
    }
    // Every reason of the reading half has a case (the locating half is covered by the tests above), and every
    // reason has its own word.
    const InputRefusal reading[] = {InputRefusal::GlobalUnreadable, InputRefusal::GraphicsNull, InputRefusal::HolderUnreadable,
                                    InputRefusal::HolderNull, InputRefusal::TerrainUnreadable, InputRefusal::TerrainNull,
                                    InputRefusal::NodeUnreadable, InputRefusal::NodeNull, InputRefusal::LightHolderUnreadable,
                                    InputRefusal::LightHolderNull, InputRefusal::LightUnreadable, InputRefusal::LightNull,
                                    InputRefusal::ScaleUnreadable, InputRefusal::HeightsNull, InputRefusal::NormalCacheSet,
                                    InputRefusal::VertexCount, InputRefusal::CellSize, InputRefusal::HeightScale,
                                    InputRefusal::Origin, InputRefusal::Light, InputRefusal::SunDirection,
                                    InputRefusal::HeightsUnreadable};
    for (InputRefusal r : reading) {
        TK_CHECK(seen[static_cast<uint32_t>(r)]);
    }
    const uint32_t last = static_cast<uint32_t>(InputRefusal::HeightsUnreadable);
    for (uint32_t i = 0; i <= last; ++i) {
        const char* wi = input_refusal_word(static_cast<InputRefusal>(i));
        TK_CHECK(wi != nullptr && strcmp(wi, "unknown") != 0);
        for (uint32_t j = i + 1; j <= last; ++j) {
            TK_CHECK(strcmp(wi, input_refusal_word(static_cast<InputRefusal>(j))) != 0);
        }
    }
    TK_CHECK(strcmp(input_refusal_word(static_cast<InputRefusal>(last + 1)), "unknown") == 0);
    TK_CHECK(strcmp(input_refusal_word(InputRefusal::None), "none") == 0);
    // The words of the lightmap's own reasons are the lightmap's.
    TK_CHECK(strcmp(input_refusal_word(InputRefusal::SunDirection), refusal_word(Refusal::SunDirection)) == 0);
    TK_CHECK(strcmp(input_refusal_word(InputRefusal::VertexCount), refusal_word(Refusal::VertexCount)) == 0);
}

void test_a_null_output_or_view_reads_nothing() {
    World w(kBuilds[0]);
    EngineInputs out = sentinel();
    TK_CHECK(read_engine_inputs(w.fe.memory(), w.globals(), nullptr) == InputRefusal::NoWindow);
    TK_CHECK(read_engine_inputs(EngineMemory{nullptr, nullptr}, w.globals(), &out) == InputRefusal::GlobalUnreadable);
    TK_CHECK(same_bytes(out, sentinel()));
}

// ---- the shell: one ERROR line and the stock path, never a hook

CivmlPhaseInfo phase(uint32_t which) {
    CivmlPhaseInfo p = {};
    p.struct_size = sizeof p;
    p.phase = which;
    p.context = CIVML_CTX_C;
    return p;
}

// A shell that has passed its code-ready pre-flight on `b`, with the fake engine as the exe.
struct ShellRig {
    FakeHost host;
    Shell    shell;
    World    world;
    explicit ShellRig(const Build& b) : host(), shell(), world(b) {
        host.build_label = b.label;
        host.exe_base = reinterpret_cast<const void*>(static_cast<uintptr_t>(kImageBase));
        host.exe_image_size = b.image_size;
        host.verify_addresses[1] = reinterpret_cast<void*>(static_cast<uintptr_t>(world.fill_va));   // the 2nd site: fill
        TK_CHECK_EQ(shell.init(host.handle(), &host.api, &civml_sig_find), CIVML_OK);
        const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
        TK_CHECK_EQ(shell.on_phase(&p), CIVML_OK);
        host.reset_record();
    }
};

void test_the_shell_reads_a_valid_fill_through_the_window_it_matched() {
    for (const Build& b : kBuilds) {
        ShellRig r(b);
        const uint64_t before = r.world.fe.fingerprint();
        EngineInputs in = sentinel();
        TK_CHECK(r.shell.read_inputs(r.world.fe.memory(), &in));
        TK_CHECK_EQ(in.geometry.a, kA);
        TK_CHECK_EQ(in.scale_bits, 10u);
        TK_CHECK_EQ(r.host.line_count, 0u);   // a good fill logs nothing
        TK_CHECK_EQ(r.host.hook_calls, 0u);
        TK_CHECK(r.world.fe.fingerprint() == before);
        // The second fill finds the same answer (the globals are kept, not read again from the code).
        const uint32_t views_after_first = r.world.fe.views;
        TK_CHECK(r.shell.read_inputs(r.world.fe.memory(), &in));
        TK_CHECK(r.world.fe.views - views_after_first < views_after_first);   // no second look at the window
    }
}

void test_the_shell_answers_each_refusal_with_one_error_line_and_the_stock_path() {
    ShellRig r(kBuilds[1]);
    EngineInputs in = sentinel();
    // An input the engine does not have yet, as at the first fill of a game: a refusal, not a state.
    r.world.fe.put32(kT + kHeightsOff, 0);
    TK_CHECK(!r.shell.read_inputs(r.world.fe.memory(), &in));
    TK_CHECK_EQ(r.host.line_count, 1u);
    TK_CHECK_EQ(r.host.lines_at(CIVML_LOG_ERROR), 1u);
    TK_CHECK(r.host.logged("heights-null"));
    TK_CHECK(r.host.logged("not drawn by the module"));
    TK_CHECK(same_bytes(in, sentinel()));
    TK_CHECK_EQ(r.host.hook_calls, 0u);
    TK_CHECK_EQ(r.host.disable_calls, 0u);   // a refused fill is not a disabled module
    // A second kind of refusal on the next fill: its own reason, its own one line.
    r.world.fe.put32(kT + kHeightsOff, kHeights);
    r.world.fe.putf(kLight + kDirOff + 8, -3.0f);
    r.host.reset_record();
    TK_CHECK(!r.shell.read_inputs(r.world.fe.memory(), &in));
    TK_CHECK_EQ(r.host.line_count, 1u);
    TK_CHECK(r.host.logged("sun-direction"));
    // Repaired: the next fill succeeds, with nothing latched from the refusals.
    r.world.fe.putf(kLight + kDirOff + 8, -0.7f);
    r.host.reset_record();
    TK_CHECK(r.shell.read_inputs(r.world.fe.memory(), &in));
    TK_CHECK_EQ(r.host.line_count, 0u);
    TK_CHECK_EQ(in.geometry.b, kB);
}

void test_the_shell_refuses_an_operand_outside_the_image_with_that_reason() {
    ShellRig r(kBuilds[0]);
    r.world.fe.put32(r.world.fill_va + kScaleOperandOffset, kImageBase + kBuilds[0].image_size + 0x1000u);
    EngineInputs in = sentinel();
    TK_CHECK(!r.shell.read_inputs(r.world.fe.memory(), &in));
    TK_CHECK_EQ(r.host.lines_at(CIVML_LOG_ERROR), 1u);
    TK_CHECK(r.host.logged("scale-operand-outside-image"));
    TK_CHECK(same_bytes(in, sentinel()));
    // Fixed in the code (it never is, in a real process): found again, since a failed locate keeps nothing.
    r.world.fe.put32(r.world.fill_va + kScaleOperandOffset, kBuilds[0].scale_global);
    r.host.reset_record();
    TK_CHECK(r.shell.read_inputs(r.world.fe.memory(), &in));
}

void test_the_shell_refuses_before_the_window_is_verified_and_logs_nothing_once_disabled() {
    // Before code-ready there is no verified window: a refusal for that reason.
    FakeHost host;
    Shell    shell;
    World    world(kBuilds[1]);
    host.build_label = kBuilds[1].label;
    TK_CHECK_EQ(shell.init(host.handle(), &host.api, &civml_sig_find), CIVML_OK);
    host.reset_record();
    EngineInputs in = sentinel();
    TK_CHECK(!shell.read_inputs(world.fe.memory(), &in));
    TK_CHECK_EQ(host.lines_at(CIVML_LOG_ERROR), 1u);
    TK_CHECK(host.logged("no-window"));
    TK_CHECK_EQ(world.fe.views, 0u);   // the engine's memory was not touched
    // A loader that verified the window but gave no address: the same refusal.
    const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(shell.on_phase(&p), CIVML_OK);
    host.reset_record();
    TK_CHECK(!shell.read_inputs(world.fe.memory(), &in));
    TK_CHECK_EQ(host.lines_at(CIVML_LOG_ERROR), 0u);   // the same reason as the line above: said once, not on every fill
    // A disabled module logs nothing and answers the stock path.
    shell.shutdown();
    host.reset_record();
    TK_CHECK(!shell.read_inputs(world.fe.memory(), &in));
    TK_CHECK_EQ(host.line_count, 0u);
    TK_CHECK(same_bytes(in, sentinel()));
    // A shell never initialised, and a null output.
    Shell fresh;
    TK_CHECK(!fresh.read_inputs(world.fe.memory(), &in));
    ShellRig r(kBuilds[0]);
    TK_CHECK(!r.shell.read_inputs(r.world.fe.memory(), nullptr));
}

}  // namespace

void run_engine_input_tests() {
    (void)kPoison;
    TK_RUN(test_the_same_global_is_found_from_the_window_of_each_published_build);
    TK_RUN(test_both_operands_are_wildcard_runs_of_the_published_mask);
    TK_RUN(test_an_operand_outside_the_image_is_refused);
    TK_RUN(test_the_other_ways_a_window_can_fail_to_give_its_globals);
    TK_RUN(test_a_fully_valid_image_is_read_whole);
    TK_RUN(test_every_structural_check_is_its_own_refusal_and_leaves_nothing_behind);
    TK_RUN(test_a_null_output_or_view_reads_nothing);
    TK_RUN(test_the_shell_reads_a_valid_fill_through_the_window_it_matched);
    TK_RUN(test_the_shell_answers_each_refusal_with_one_error_line_and_the_stock_path);
    TK_RUN(test_the_shell_refuses_an_operand_outside_the_image_with_that_reason);
    TK_RUN(test_the_shell_refuses_before_the_window_is_verified_and_logs_nothing_once_disabled);
}

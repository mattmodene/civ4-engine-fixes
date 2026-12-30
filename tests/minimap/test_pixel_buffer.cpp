// tests/minimap/test_pixel_buffer.cpp
//
// Purpose: native tests (host compiler, ASan and UBSan) of how the minimap module reaches and checks the engine's
//          pixel buffer (modules/minimap/core/pixel_buffer.h) against a fake buffer (tests/minimap/fake_buffer.h):
//          a buffer that is exactly the planned one is accepted whole, for 3 and for 4 bytes a texel, with the
//          pixels, the size and the revision word where the engine's layout puts them; every structural check
//          (the chain, the level and layer counts, the bytes a texel, the planned size, the offsets, the
//          allocator's layout, writability) is its own refusal word with the output untouched and nothing
//          written; a buffer one byte, one row or one texel short of the plan is refused whatever else is right;
//          and the revision bump is one plain add.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <string.h>

#include "modules/minimap/core/pixel_buffer.h"
#include "tests/minimap/fake_buffer.h"
#include "tests/minimap/suite.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef::minimap;
using namespace fakeeng;

namespace {

BufferPlan plan_for(const BufferSpec& s) {
    return BufferPlan{s.w, s.h, s.w - 1, s.h - 1};
}

PixelBuffer poison() {
    PixelBuffer p;
    memset(&p, 0xA7, sizeof p);
    return p;
}

bool untouched(const PixelBuffer& p) {
    PixelBuffer q = poison();
    return memcmp(&p, &q, sizeof p) == 0;
}

void test_a_buffer_that_is_exactly_the_plan_is_accepted_whole() {
    for (uint32_t bpp = 3; bpp <= 4; ++bpp) {
        FakeEngine fe;
        BufferSpec s;
        s.w = 16;
        s.h = 8;
        s.bpp = bpp;
        const BufferAt at = build_buffer(&fe, s);
        PixelBuffer out = poison();
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), at.holder, plan_for(s), &out) == BufferRefusal::None);
        TK_CHECK_EQ(out.width, 16u);
        TK_CHECK_EQ(out.height, 8u);
        TK_CHECK_EQ(out.bpp, bpp);
        TK_CHECK_EQ(out.bytes, static_cast<size_t>(16 * 8 * bpp));
        TK_CHECK(out.pixels == fe.at(at.data, 16 * 8 * bpp));          // the pixel base is the storage's first byte
        TK_CHECK(out.revision == reinterpret_cast<uint32_t*>(fe.at(at.buffer + kRevOff, 4)));
    }
}

void test_the_image_may_be_smaller_than_the_texture_but_not_larger() {
    FakeEngine fe;
    BufferSpec s;
    const BufferAt at = build_buffer(&fe, s);
    PixelBuffer out = poison();
    TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), at.holder, BufferPlan{s.w, s.h, 1, 1}, &out) == BufferRefusal::None);
    out = poison();
    TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), at.holder, BufferPlan{s.w, s.h, s.w + 1, s.h}, &out) ==
             BufferRefusal::SizeDiffers);
    TK_CHECK(untouched(out));
}

// Each broken field of the buffer gives its own word, and the output stays as it was.
void test_every_structural_check_is_its_own_refusal() {
    struct Case {
        const char* word;
        BufferRefusal want;
        BufferSpec    spec;
    };
    BufferSpec base;
    Case cases[12];
    unsigned n = 0;
    auto add = [&](const char* word, BufferRefusal want, BufferSpec spec) { cases[n++] = Case{word, want, spec}; };
    BufferSpec x;
    x = base; x.levels = 2;      add("buffer-levels", BufferRefusal::Levels, x);
    x = base; x.levels = 0;      add("buffer-levels", BufferRefusal::Levels, x);
    x = base; x.layers = 2;      add("buffer-layers", BufferRefusal::Layers, x);
    x = base; x.bpp = 0;         add("buffer-bpp", BufferRefusal::BytesPerTexel, x);   // a compressed format
    x = base; x.bpp = 2;         add("buffer-bpp", BufferRefusal::BytesPerTexel, x);
    x = base; x.bpp = 8;         add("buffer-bpp", BufferRefusal::BytesPerTexel, x);
    x = base; x.oend_delta = -1; add("buffer-offsets", BufferRefusal::Offsets, x);     // one byte short
    x = base; x.oend_delta = 1;  add("buffer-offsets", BufferRefusal::Offsets, x);     // one byte long
    x = base; x.first_offset = 4; add("buffer-offsets", BufferRefusal::Offsets, x);
    x = base; x.wtab_shift = 16; add("buffer-layout", BufferRefusal::Layout, x);
    x = base; x.wtab_shift = -4; add("buffer-layout", BufferRefusal::Layout, x);
    TK_CHECK_EQ(n, 11u);
    for (unsigned i = 0; i < n; ++i) {
        FakeEngine fe;
        const BufferAt at = build_buffer(&fe, cases[i].spec);
        const uint64_t before = fe.fingerprint();
        PixelBuffer out = poison();
        const BufferRefusal got = read_pixel_buffer(fe.memory(), fe.writer(), at.holder, plan_for(base), &out);
        TK_CHECK(got == cases[i].want);
        TK_CHECK(strcmp(buffer_refusal_word(got), cases[i].word) == 0);
        TK_CHECK(untouched(out));
        TK_CHECK_EQ(fe.fingerprint(), before);   // reading wrote nothing
    }
}

// A buffer one byte, one row or one texel short of the plan is never written to, whatever its tables say.
void test_a_buffer_one_byte_one_row_or_one_texel_short_is_refused() {
    BufferSpec plan;
    plan.w = 32;
    plan.h = 16;
    const BufferPlan p = plan_for(plan);
    struct Short {
        uint32_t w, h;
        int32_t  oend_delta;
        BufferRefusal want;
    };
    const Short shorts[] = {
        {plan.w, plan.h, -1, BufferRefusal::Offsets},                 // one byte
        {plan.w, plan.h - 1, 0, BufferRefusal::SizeDiffers},          // one row
        {plan.w - 1, plan.h, 0, BufferRefusal::SizeDiffers},          // one texel across
        {plan.w, plan.h, -static_cast<int32_t>(plan.bpp), BufferRefusal::Offsets},  // one texel's bytes
    };
    for (const Short& sh : shorts) {
        FakeEngine fe;
        BufferSpec s;
        s.w = sh.w;
        s.h = sh.h;
        s.oend_delta = sh.oend_delta;
        const BufferAt at = build_buffer(&fe, s);
        PixelBuffer out = poison();
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), at.holder, p, &out) == sh.want);
        TK_CHECK(untouched(out));
    }
}

void test_a_broken_chain_is_refused_at_each_link() {
    BufferSpec s;
    {
        FakeEngine fe;
        build_buffer(&fe, s);
        PixelBuffer out = poison();
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), 0, plan_for(s), &out) == BufferRefusal::HolderNull);
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), 0x07000000u, plan_for(s), &out) ==
                 BufferRefusal::TextureUnreadable);
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), 0xFFFFFFFEu, plan_for(s), &out) ==
                 BufferRefusal::TextureUnreadable);
        TK_CHECK(untouched(out));
    }
    {
        FakeEngine fe;
        build_buffer(&fe, s);
        fe.put32(kHolderAddr + kTextureOff, 0);
        PixelBuffer out = poison();
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), kHolderAddr, plan_for(s), &out) == BufferRefusal::TextureNull);
    }
    {
        FakeEngine fe;
        build_buffer(&fe, s);
        fe.put32(kHolderAddr + kTextureOff, 0x07000000u);   // the texture pointer leads nowhere
        PixelBuffer out = poison();
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), kHolderAddr, plan_for(s), &out) ==
                 BufferRefusal::BufferUnreadable);
        fe.put32(kHolderAddr + kTextureOff, kTextureAddr);
        fe.put32(kTextureAddr + kBufferOff, 0x07000000u);   // the buffer pointer leads nowhere
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), kHolderAddr, plan_for(s), &out) ==
                 BufferRefusal::FieldsUnreadable);
        fe.put32(kTextureAddr + kBufferOff, 0);
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), kHolderAddr, plan_for(s), &out) == BufferRefusal::BufferNull);
        fe.put32(kTextureAddr + kBufferOff, kBufferAddr + 0x20);   // the object is shorter than its fields
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), kHolderAddr, plan_for(s), &out) ==
                 BufferRefusal::FieldsUnreadable);
        TK_CHECK(untouched(out));
    }
    {
        FakeEngine fe;
        build_buffer(&fe, s);
        fe.put32(kBufferAddr + kWtabOff, 0x07000000u);   // a table pointer into nothing
        PixelBuffer out = poison();
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), kHolderAddr, plan_for(s), &out) ==
                 BufferRefusal::TablesUnreadable);
        TK_CHECK(untouched(out));
    }
}

void test_a_range_the_engine_does_not_let_us_write_is_refused() {
    BufferSpec s;
    {
        FakeEngine fe;
        const BufferAt at = build_buffer(&fe, s);
        fe.deny_base = at.data;    // the pixel storage is read-only
        fe.deny_len = at.pixel_bytes;
        PixelBuffer out = poison();
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), at.holder, plan_for(s), &out) == BufferRefusal::NotWritable);
        TK_CHECK(untouched(out));
    }
    {
        FakeEngine fe;
        const BufferAt at = build_buffer(&fe, s);
        fe.deny_base = at.buffer + kRevOff;   // the revision word is read-only
        fe.deny_len = 4;
        PixelBuffer out = poison();
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), at.holder, plan_for(s), &out) == BufferRefusal::NotWritable);
        TK_CHECK(untouched(out));
    }
    {
        FakeEngine fe;
        const BufferAt at = build_buffer(&fe, s);
        const EngineWrite none = {nullptr, nullptr, nullptr};
        PixelBuffer out = poison();
        TK_CHECK(read_pixel_buffer(fe.memory(), none, at.holder, plan_for(s), &out) == BufferRefusal::NotWritable);
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), at.holder, plan_for(s), nullptr) == BufferRefusal::NotWritable);
    }
}

void test_the_revision_bump_is_one_plain_add() {
    FakeEngine fe;
    BufferSpec s;
    s.revision = 41;
    const BufferAt at = build_buffer(&fe, s);
    PixelBuffer out = poison();
    TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), at.holder, plan_for(s), &out) == BufferRefusal::None);
    TK_CHECK_EQ(fe.get32(at.buffer + kRevOff), 41u);   // reading does not bump
    bump_revision(out);
    TK_CHECK_EQ(fe.get32(at.buffer + kRevOff), 42u);
    bump_revision(out);
    TK_CHECK_EQ(fe.get32(at.buffer + kRevOff), 43u);
}

// The unit asks the engine for the whole of the pixel storage, not a byte less: a read-only page over only the LAST
// byte must refuse (cpp-tester, mutation survivor of 2026-12-01: a range one byte short passed every test).
void test_the_whole_pixel_storage_is_requested_writable_down_to_its_last_byte() {
    for (uint32_t bpp = 3; bpp <= 4; ++bpp) {
        BufferSpec s;
        s.bpp = bpp;
        FakeEngine fe;
        const BufferAt at = build_buffer(&fe, s);
        fe.deny_base = at.data + at.pixel_bytes - 1;
        fe.deny_len = 1;
        PixelBuffer out = poison();
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), at.holder, plan_for(s), &out) == BufferRefusal::NotWritable);
        TK_CHECK(untouched(out));
        // The byte just past the storage is not part of the request.
        FakeEngine fe2;
        const BufferAt at2 = build_buffer(&fe2, s);
        fe2.deny_base = at2.data + at2.pixel_bytes;
        fe2.deny_len = 1;
        out = poison();
        TK_CHECK(read_pixel_buffer(fe2.memory(), fe2.writer(), at2.holder, plan_for(s), &out) == BufferRefusal::None);
    }
}

// The allocator rounds the pixel data up to four bytes before the tables: a texel count that is not a multiple of
// four (one or two texels of three bytes) is accepted at the rounded layout, and refused at the unrounded one.
void test_pixel_data_of_a_size_that_is_not_a_multiple_of_four_is_found_at_the_rounded_layout() {
    const uint32_t sizes[][2] = {{1, 1}, {2, 1}, {1, 2}, {3, 1}};
    for (const auto& wh : sizes) {
        BufferSpec s;
        s.w = wh[0];
        s.h = wh[1];
        s.bpp = 3;
        FakeEngine fe;
        const BufferAt at = build_buffer(&fe, s);
        PixelBuffer out = poison();
        TK_CHECK(read_pixel_buffer(fe.memory(), fe.writer(), at.holder, BufferPlan{s.w, s.h, s.w, s.h}, &out) ==
                 BufferRefusal::None);
        TK_CHECK_EQ(out.bytes, static_cast<size_t>(s.w * s.h * 3));
        BufferSpec bad = s;
        bad.wtab_shift = -1;   // the width table one byte early: the unrounded layout
        FakeEngine fe2;
        const BufferAt at2 = build_buffer(&fe2, bad);
        out = poison();
        TK_CHECK(read_pixel_buffer(fe2.memory(), fe2.writer(), at2.holder, BufferPlan{s.w, s.h, s.w, s.h}, &out) ==
                 BufferRefusal::Layout);
    }
}

void test_every_refusal_has_a_distinct_word() {
    const BufferRefusal all[] = {BufferRefusal::None,           BufferRefusal::HolderNull,       BufferRefusal::TextureUnreadable,
                                 BufferRefusal::TextureNull,    BufferRefusal::BufferUnreadable, BufferRefusal::BufferNull,
                                 BufferRefusal::FieldsUnreadable, BufferRefusal::TablesUnreadable, BufferRefusal::Levels,
                                 BufferRefusal::Layers,         BufferRefusal::BytesPerTexel,    BufferRefusal::SizeDiffers,
                                 BufferRefusal::Offsets,        BufferRefusal::Layout,           BufferRefusal::NotWritable};
    for (unsigned i = 0; i < sizeof all / sizeof all[0]; ++i) {
        for (unsigned j = i + 1; j < sizeof all / sizeof all[0]; ++j) {
            TK_CHECK(strcmp(buffer_refusal_word(all[i]), buffer_refusal_word(all[j])) != 0);
        }
        TK_CHECK(strcmp(buffer_refusal_word(all[i]), "unknown") != 0);
    }
}

}  // namespace

void run_pixel_buffer_tests() {
    TK_RUN(test_a_buffer_that_is_exactly_the_plan_is_accepted_whole);
    TK_RUN(test_the_image_may_be_smaller_than_the_texture_but_not_larger);
    TK_RUN(test_every_structural_check_is_its_own_refusal);
    TK_RUN(test_a_buffer_one_byte_one_row_or_one_texel_short_is_refused);
    TK_RUN(test_a_broken_chain_is_refused_at_each_link);
    TK_RUN(test_a_range_the_engine_does_not_let_us_write_is_refused);
    TK_RUN(test_the_whole_pixel_storage_is_requested_writable_down_to_its_last_byte);
    TK_RUN(test_pixel_data_of_a_size_that_is_not_a_multiple_of_four_is_found_at_the_rounded_layout);
    TK_RUN(test_the_revision_bump_is_one_plain_add);
    TK_RUN(test_every_refusal_has_a_distinct_word);
}

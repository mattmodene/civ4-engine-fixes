// tests/minimap/test_direct_create.cpp
//
// Purpose: native tests (host compiler, ASan and UBSan) of the direct create's two units (modules/minimap/core/
//          direct_create.h) against a fake engine: `follow_direct` (every operand read from the live bytes of the verified
//          windows, every refusal word) and `direct_make` (the call order and arguments, the counts and flags the
//          engine's create leaves, the all-ones clear, every refusal and what each releases). The fakes record each engine
//          call; nothing here calls engine code or holds a byte of it.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <string.h>

#include <string>
#include <vector>

#include "modules/minimap/core/direct_create.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "modules/minimap/core/shell.h"
#include "tests/minimap/fake_buffer.h"
#include "tests/minimap/fake_direct.h"
#include "tests/minimap/fake_engine.h"
#include "tests/minimap/suite.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef;
using namespace civ4cef::minimap;
using namespace fakeeng;

namespace {

// ---- follow_direct over synthetic windows

constexpr uint32_t kImgBase = 0x400000u, kImgSize = 0x800000u;
constexpr uint32_t kTailAt = 0x47a18cu, kWrapAt = 0x47a2a0u, kMgrAt = 0x4a55b0u;
constexpr uint32_t kCtorAt = 0x50ecd0u, kFactoryAt = 0x699720u, kKindAt = 0x45ab00u, kFillAt = 0x479bb0u, kAllocAt = 0x4f4320u;
constexpr uint32_t kFormat = 0x5aef40u, kName = 0x599b04u, kDesc = 0x5ca91cu, kGlobal = 0x68733cu;

struct Mask {
    std::vector<uint8_t> bytes;
    CivmlWindow          window;
    Mask(uint32_t length, std::vector<uint32_t> operand_offsets) : bytes(length, 0xFFu), window() {
        for (uint32_t o : operand_offsets) {
            for (uint32_t k = 0; k < 4; ++k) {
                bytes[o + k] = 0;
            }
        }
        window.mask = bytes.data();
        window.length = length;
    }
};

// The set the unit follows, all consistent, in a fake image; a test breaks one thing.
struct World {
    FakeEngine fe;
    Mask       tail{0xDAu, {kTailFormat, kTailAlloc, kTailCtor, kTailWrap, kTailGlobal, kTailFill}};
    Mask       wrap{0x38u, {kWrapManager, kWrapName, kWrapFactory, kWrapClass, kWrapKindOf}};
    Mask       mgr{0x2Au, {kManagerAlloc}};
    DirectWindows w = {};

    static uint32_t rel(uint32_t at, uint32_t off, uint32_t target) { return target - (at + off + 4u); }

    World() {
        fe.map(kTailAt, 0xDA);
        fe.map(kWrapAt, 0x38);
        fe.map(kMgrAt, 0x2A);
        fe.put32(kTailAt + kTailFormat, kFormat);
        fe.put32(kTailAt + kTailAlloc, rel(kTailAt, kTailAlloc, kAllocAt));
        fe.put32(kTailAt + kTailCtor, rel(kTailAt, kTailCtor, kCtorAt));
        fe.put32(kTailAt + kTailWrap, rel(kTailAt, kTailWrap, kWrapAt));
        fe.put32(kTailAt + kTailGlobal, kGlobal);
        fe.put32(kTailAt + kTailFill, rel(kTailAt, kTailFill, kFillAt));
        fe.put32(kWrapAt + kWrapManager, rel(kWrapAt, kWrapManager, kMgrAt));
        fe.put32(kWrapAt + kWrapName, kName);
        fe.put32(kWrapAt + kWrapFactory, rel(kWrapAt, kWrapFactory, kFactoryAt));
        fe.put32(kWrapAt + kWrapClass, kDesc);
        fe.put32(kWrapAt + kWrapKindOf, rel(kWrapAt, kWrapKindOf, kKindAt));
        fe.put32(kMgrAt + kManagerAlloc, rel(kMgrAt, kManagerAlloc, kAllocAt));
        w.tail = {&tail.window, kTailAt, true};
        w.wrap = {&wrap.window, kWrapAt, true};
        w.manager = {&mgr.window, kMgrAt, true};
        w.ctor = {nullptr, kCtorAt, true};
        w.factory = {nullptr, kFactoryAt, true};
        w.kind_of = {nullptr, kKindAt, true};
        w.fill_address = kFillAt;
        w.terrain_global = kGlobal;
    }
    FollowRefusal run(DirectAddrs* out = nullptr) {
        DirectAddrs a = {};
        return follow_direct(fe.memory(), ImageRange{kImgBase, kImgSize}, w, out != nullptr ? out : &a);
    }
};

void test_follow_reads_every_operand_and_the_function_addresses_are_the_verified_windows() {
    World       w;
    DirectAddrs a = {};
    TK_CHECK(w.run(&a) == FollowRefusal::None);
    TK_CHECK_EQ(a.format, kFormat);
    TK_CHECK_EQ(a.alloc, kAllocAt);
    TK_CHECK_EQ(a.name, kName);
    TK_CHECK_EQ(a.desc, kDesc);
    TK_CHECK_EQ(a.ctor, kCtorAt);
    TK_CHECK_EQ(a.manager, kMgrAt);
    TK_CHECK_EQ(a.factory, kFactoryAt);
    TK_CHECK_EQ(a.kind_of, kKindAt);
}

void test_a_window_of_the_set_that_is_not_verified_is_a_named_refusal() {
    for (int which = 0; which < 3; ++which) {
        World w;
        (which == 0 ? w.w.tail : which == 1 ? w.w.wrap : w.w.manager).ready = false;
        TK_CHECK(w.run() == FollowRefusal::NotReady);
    }
    World w;
    w.w.tail.window = nullptr;  // ready but no window: the same refusal
    TK_CHECK(w.run() == FollowRefusal::NotReady);
}

void test_an_unreadable_or_short_window_is_refused_and_the_output_is_untouched() {
    World w;
    w.fe.resize(kTailAt, 0x10);  // the window's bytes cannot be viewed whole
    DirectAddrs a;
    memset(&a, 0xAB, sizeof a);
    DirectAddrs before = a;
    TK_CHECK(w.run(&a) == FollowRefusal::Unreadable);
    TK_CHECK(memcmp(&a, &before, sizeof a) == 0);
    World s;
    s.tail.window.length = 0xD0;  // ends before the fill operand
    TK_CHECK(s.run() == FollowRefusal::Unreadable);
    World n;
    n.tail.window.mask = nullptr;
    TK_CHECK(n.run() == FollowRefusal::Unreadable);
}

void test_an_operand_that_is_not_all_wildcard_in_the_mask_is_refused() {
    const uint32_t offsets[] = {kTailFormat, kTailAlloc, kTailCtor, kTailWrap, kTailGlobal, kTailFill};
    for (uint32_t off : offsets) {
        for (uint32_t k = 0; k < 4; ++k) {  // any one of the four bytes compared
            World w;
            w.tail.bytes[off + k] = 0xFF;
            TK_CHECK(w.run() == FollowRefusal::NotMasked);
        }
    }
    World w;
    w.wrap.bytes[kWrapName + 3] = 0xFF;
    TK_CHECK(w.run() == FollowRefusal::NotMasked);
    World m;
    m.mgr.bytes[kManagerAlloc] = 0xFF;
    TK_CHECK(m.run() == FollowRefusal::NotMasked);
}

void test_an_absolute_operand_outside_the_image_is_refused() {
    const uint32_t bad[] = {0u, kImgBase - 4, kImgBase + kImgSize - 3, kImgBase + kImgSize, 0xFFFFFFFFu};
    for (uint32_t v : bad) {
        World a;
        a.fe.put32(kTailAt + kTailFormat, v);
        TK_CHECK(a.run() == FollowRefusal::OutsideImage);
        World b;
        b.fe.put32(kWrapAt + kWrapName, v);
        TK_CHECK(b.run() == FollowRefusal::OutsideImage);
        World c;
        c.fe.put32(kWrapAt + kWrapClass, v);
        TK_CHECK(c.run() == FollowRefusal::OutsideImage);
    }
    // The last word that fits is accepted.
    World ok;
    ok.fe.put32(kTailAt + kTailFormat, kImgBase + kImgSize - 4);
    TK_CHECK(ok.run() == FollowRefusal::None);
}

void test_a_call_target_that_is_not_its_verified_window_is_refused() {
    struct Case {
        uint32_t window_at, off, wrong;
    };
    const Case cases[] = {{kTailAt, kTailCtor, kCtorAt + 1}, {kTailAt, kTailWrap, kWrapAt + 16}, {kTailAt, kTailFill, kFillAt - 1},
                          {kWrapAt, kWrapManager, kMgrAt + 1}, {kWrapAt, kWrapFactory, kFactoryAt + 4}, {kWrapAt, kWrapKindOf, kKindAt + 2}};
    for (const Case& c : cases) {
        World w;
        w.fe.put32(c.window_at + c.off, World::rel(c.window_at, c.off, c.wrong));
        TK_CHECK(w.run() == FollowRefusal::TargetMismatch);
    }
    // A callee that is not verified is as good as a mismatch.
    World a;
    a.w.ctor.ready = false;
    TK_CHECK(a.run() == FollowRefusal::TargetMismatch);
    World b;
    b.w.factory.ready = false;
    TK_CHECK(b.run() == FollowRefusal::TargetMismatch);
    World c;
    c.w.kind_of.ready = false;
    TK_CHECK(c.run() == FollowRefusal::TargetMismatch);
}

void test_the_two_windows_that_name_the_allocation_routine_must_agree() {
    World w;
    w.fe.put32(kMgrAt + kManagerAlloc, World::rel(kMgrAt, kManagerAlloc, kAllocAt + 0x10));
    TK_CHECK(w.run() == FollowRefusal::AllocDisagree);
}

void test_the_terrain_global_of_the_create_must_be_the_fill_windows() {
    World w;
    w.w.terrain_global = kGlobal + 4;
    TK_CHECK(w.run() == FollowRefusal::GlobalMismatch);
}

void test_a_relative_target_is_decoded_with_a_negative_displacement_and_wraps_modulo_2_32() {
    World w;
    // The wrap lies below the tail here: a negative displacement.
    TK_CHECK(static_cast<int32_t>(World::rel(kTailAt, kTailWrap, kWrapAt)) > 0);
    World n;
    n.fe.put32(kMgrAt + kManagerAlloc, World::rel(kMgrAt, kManagerAlloc, kAllocAt));
    TK_CHECK(static_cast<int32_t>(World::rel(kTailAt, kTailFill, kFillAt)) < 0);  // the fill lies below the tail
    TK_CHECK(n.run() == FollowRefusal::None);
    // The window's own place near the top of the 32-bit space: the sum wraps as the processor's does.
    uint32_t out = 0;
    Mask     m(8, {2});
    FakeEngine fe;
    fe.map(0xFFFFFFF0u - 0x10u, 0x20);
    const uint32_t at = 0xFFFFFFF0u - 0x10u;
    fe.put32(at + 2, 0x40u);
    TK_CHECK(read_operand(fe.memory(), m.window, at, 2, OperandKind::Rel32, &out) == FollowRefusal::None);
    TK_CHECK_EQ(out, at + 2u + 4u + 0x40u);
    (void)w;
}

// The operand offsets in direct_create.h are tied to the committed masks, not to the tests' own synthetic windows: in the
// compiled-in table each is a 4-byte wildcard run with a compared byte before it and one after it, inside the window.
void test_every_operand_offset_is_a_four_byte_wildcard_run_in_the_committed_mask() {
    struct Row {
        const char* name;
        uint32_t    offsets[6];
        uint32_t    count;
    };
    const Row rows[] = {{kWindowCreateTail, {kTailFormat, kTailAlloc, kTailCtor, kTailWrap, kTailGlobal, kTailFill}, 6},
                        {kWindowWrap, {kWrapManager, kWrapName, kWrapFactory, kWrapClass, kWrapKindOf}, 5},
                        {kWindowManager, {kManagerAlloc}, 1}};
    for (const Row& r : rows) {
        const CivmlWindow* w = civml_sig_find("gog-4a0c27e6", r.name);
        TK_CHECK(w != nullptr);
        if (w == nullptr) {
            continue;
        }
        for (uint32_t i = 0; i < r.count; ++i) {
            const uint32_t o = r.offsets[i];
            TK_CHECK(o >= 1 && o + 4 < w->length);
            if (o < 1 || o + 4 >= w->length) {
                continue;
            }
            TK_CHECK(w->mask[o - 1] != 0u);                 // a compared byte before the operand
            for (uint32_t k = 0; k < 4; ++k) {
                TK_CHECK_EQ(w->mask[o + k], 0u);            // the four operand bytes are wildcards
            }
            TK_CHECK(w->mask[o + 4] != 0u);                 // and one after it
        }
    }
}

void test_follow_words_are_distinct_and_lower_case() {
    const FollowRefusal all[] = {FollowRefusal::None,       FollowRefusal::NotReady,       FollowRefusal::Unreadable,
                                 FollowRefusal::NotMasked,  FollowRefusal::OutsideImage,   FollowRefusal::TargetMismatch,
                                 FollowRefusal::AllocDisagree, FollowRefusal::GlobalMismatch};
    for (size_t i = 0; i < sizeof all / sizeof all[0]; ++i) {
        for (const char* p = follow_refusal_word(all[i]); *p != '\0'; ++p) {
            TK_CHECK((*p >= 'a' && *p <= 'z') || *p == '-');
        }
        for (size_t j = i + 1; j < sizeof all / sizeof all[0]; ++j) {
            TK_CHECK(strcmp(follow_refusal_word(all[i]), follow_refusal_word(all[j])) != 0);
        }
    }
}

// ---- direct_make

constexpr uint32_t kHolder = kHolderAddr;

struct Make {
    FakeEngine fe;
    FakeDirect fd;
    SizePlan   plan = {1, 1, 2100, 20, 4096, 32, 4096, 4096u * 32u * 4u};
    uint32_t   old_texture = 0x06000000u;
    explicit Make(bool with_old = false) {
        fd.fe = &fe;
        fe.map(kHolder, 0x20);
        if (with_old) {
            fe.map(old_texture, 0x60);
            fe.put32(old_texture + 4, 1);
            fe.put32(kHolder + 4, old_texture);
            fd.created.push_back(old_texture);  // so the leak check counts it: it must be destroyed once
        }
    }
    DirectRefusal run() { return direct_make(fd.calls(), fe.memory(), fe.writer(), kHolder, plan); }
    uint32_t held() { return fe.get32(kHolder + 4); }
};

void test_a_direct_make_calls_the_engine_in_the_create_tails_order_with_its_arguments() {
    Make m;
    TK_CHECK(m.run() == DirectRefusal::None);
    const std::vector<std::string> want = {"reserve", "alloc 112", "construct 4096x32", "manager", "factory", "kind"};
    TK_CHECK(m.fd.log == want);
    TK_CHECK_EQ(m.fd.factory_pixels, m.fd.last_buffer);  // the factory is given the buffer
    TK_CHECK_EQ(m.fd.factory_manager, m.fd.manager_addr);
}

void test_a_direct_make_leaves_the_counts_flags_and_pixels_the_engines_create_leaves() {
    Make m;
    TK_CHECK(m.run() == DirectRefusal::None);
    const uint32_t texture = m.fd.last_texture;
    TK_CHECK_EQ(m.held(), texture);                       // stored in the holder at +4
    TK_CHECK_EQ(m.fd.refcount(texture), 1u);              // the holder's one reference
    TK_CHECK_EQ(m.fd.refcount(m.fd.last_buffer), 1u);     // the texture's; our own was dropped
    TK_CHECK_EQ(m.fe.at(texture + 0x3c, 1)[0], 0);        // the byte the wrap clears
    const BufferAt a = m.fd.at();
    const uint8_t* px = m.fe.at(a.data, a.pixel_bytes);
    for (uint32_t i = 0; i < a.pixel_bytes; ++i) {
        TK_CHECK_EQ(px[i], 0xFF);                         // every byte of bpp * width * height is 0xFF
    }
    TK_CHECK_EQ(a.pixel_bytes, 4096u * 32u * 4u);
    // The clear stops at the pixel data: the byte after it (the first table word's low byte) is not 0xFF.
    TK_CHECK(m.fe.get32(a.wtab) == 4096u);
    TK_CHECK(m.fd.destroyed.empty());
}

void test_a_three_byte_buffer_is_cleared_to_exactly_its_own_size() {
    Make m;
    m.fd.bpp = 3;
    TK_CHECK(m.run() == DirectRefusal::None);
    const BufferAt a = m.fd.at();
    TK_CHECK_EQ(a.pixel_bytes, 4096u * 32u * 3u);
    const uint8_t* px = m.fe.at(a.data, a.pixel_bytes + 4);
    TK_CHECK_EQ(px[a.pixel_bytes - 1], 0xFF);
    TK_CHECK_EQ(px[a.pixel_bytes], 0);   // not one byte past
}

void test_the_old_texture_is_released_once_and_destroyed_at_zero() {
    Make m(true);
    TK_CHECK(m.run() == DirectRefusal::None);
    TK_CHECK_EQ(m.fd.times_destroyed(m.old_texture), 1);
    TK_CHECK_EQ(m.fe.get32(m.old_texture + 4), 0u);
    TK_CHECK_EQ(m.held(), m.fd.last_texture);
    // An old texture another holder still owns is released, not destroyed.
    Make shared(true);
    shared.fe.put32(shared.old_texture + 4, 2);
    shared.fd.created.clear();
    TK_CHECK(shared.run() == DirectRefusal::None);
    TK_CHECK_EQ(shared.fd.times_destroyed(shared.old_texture), 0);
    TK_CHECK_EQ(shared.fe.get32(shared.old_texture + 4), 1u);
}

void test_two_creates_in_a_row_release_the_first_texture() {
    Make m;
    TK_CHECK(m.run() == DirectRefusal::None);
    const uint32_t first = m.fd.last_texture, first_buffer = m.fd.last_buffer;
    TK_CHECK(m.run() == DirectRefusal::None);
    TK_CHECK(m.fd.last_texture != first);
    TK_CHECK_EQ(m.fd.times_destroyed(first), 1);
    TK_CHECK_EQ(m.fd.times_destroyed(first_buffer), 1);   // the texture let its buffer go
    TK_CHECK_EQ(m.held(), m.fd.last_texture);
    TK_CHECK_EQ(m.fd.refcount(m.fd.last_texture), 1u);
}

// A refusal leaves the holder as it was, releases everything it made, and says which word.
void expect_refused(Make& m, DirectRefusal want, uint32_t holder_before) {
    TK_CHECK(m.run() == want);
    TK_CHECK_EQ(m.held(), holder_before);
}

void test_no_address_space_is_refused_before_anything_is_made() {
    Make m;
    m.fd.reserve_ok = false;
    expect_refused(m, DirectRefusal::NoAddressSpace, 0u);
    TK_CHECK(m.fd.created.empty());
    TK_CHECK_EQ(m.fd.log.size(), 1u);
}

void test_an_allocation_that_fails_is_refused_and_nothing_else_is_called() {
    Make m;
    m.fd.alloc_fails = true;
    expect_refused(m, DirectRefusal::AllocFailed, 0u);
    TK_CHECK_EQ(m.fd.log.size(), 2u);   // reserve, alloc
}

void test_a_constructor_that_does_not_return_the_object_is_refused() {
    Make m;
    m.fd.wrong_ctor_return = true;
    expect_refused(m, DirectRefusal::ConstructFailed, 0u);
    TK_CHECK_EQ(m.fd.log.size(), 3u);
}

void test_every_way_the_buffer_can_be_the_wrong_shape_is_refused_and_released() {
    struct Case {
        const char* what;
        void (*tweak)(FakeDirect*);
    };
    const Case cases[] = {{"two levels", [](FakeDirect* f) { f->levels = 2; }},
                          {"two layers", [](FakeDirect* f) { f->layers = 2; }},
                          {"compressed", [](FakeDirect* f) { f->bpp = 0; }},
                          {"two bytes", [](FakeDirect* f) { f->bpp = 2; }},
                          {"five bytes", [](FakeDirect* f) { f->bpp = 5; }},
                          {"narrow", [](FakeDirect* f) { f->w_delta = -1; }},
                          {"wide", [](FakeDirect* f) { f->w_delta = 1; }},
                          {"short", [](FakeDirect* f) { f->h_delta = -1; }},
                          {"tall", [](FakeDirect* f) { f->h_delta = 1; }},
                          {"no storage", [](FakeDirect* f) { f->no_storage = true; }},
                          {"offset table first entry not 0", [](FakeDirect* f) { f->otab_first = 4; }},
                          {"offset table last entry short", [](FakeDirect* f) { f->otab_last_delta = -4; }},
                          {"offset table last entry long", [](FakeDirect* f) { f->otab_last_delta = 4; }},
                          {"offset table pointer null", [](FakeDirect* f) { f->otab_null = true; }}};
    for (const Case& c : cases) {
        Make m(true);
        c.tweak(&m.fd);
        const uint32_t before = m.held();
        TK_CHECK(m.run() == DirectRefusal::BufferShape);
        TK_CHECK_EQ(m.held(), before);                        // the holder is as it was
        TK_CHECK_EQ(m.fe.get32(m.old_texture + 4), 1u);       // the old texture untouched
        TK_CHECK_EQ(m.fd.times_destroyed(m.fd.last_buffer), 1);  // the made buffer released to zero and destroyed once
        for (const std::string& line : m.fd.log) {
            TK_CHECK(line != "manager" && line != "factory");  // no texture was asked for
        }
    }
}

void test_a_buffer_whose_pixels_cannot_be_written_is_refused_and_released() {
    Make m;
    m.fe.deny_base = 0x04001000u;   // the pixel block: the second object the fake makes
    m.fe.deny_len = 0x100000u;
    TK_CHECK(m.run() == DirectRefusal::BufferNotWritable);
    TK_CHECK_EQ(m.held(), 0u);
    TK_CHECK(m.fd.nothing_leaked());
}

void test_a_texture_manager_that_is_null_is_refused_and_the_buffer_released() {
    Make m;
    m.fd.manager_null = true;
    expect_refused(m, DirectRefusal::ManagerNull, 0u);
    TK_CHECK(m.fd.nothing_leaked());
    TK_CHECK(m.fd.log.back() == "destroy");
}

// The one failure the stock wrap faults on: the factory returns null when the device refuses the texture.
void test_a_factory_that_returns_null_is_a_refusal_not_a_crash_and_the_holder_keeps_its_texture() {
    Make m(true);
    m.fd.factory_null = true;
    expect_refused(m, DirectRefusal::TextureFailed, m.old_texture);
    TK_CHECK_EQ(m.fe.get32(m.old_texture + 4), 1u);
    TK_CHECK_EQ(m.fd.times_destroyed(m.fd.last_buffer), 1);
    TK_CHECK_EQ(m.fd.times_destroyed(m.old_texture), 0);
}

void test_an_object_that_is_not_a_texture_is_refused_and_both_objects_released() {
    Make m;
    m.fd.kind_null = true;
    expect_refused(m, DirectRefusal::TextureKind, 0u);
    TK_CHECK(m.fd.nothing_leaked());   // the texture (count 0) and the buffer, each destroyed once
}

// The buffer's own reference count cannot be written (the first write after the constructor): the constructed buffer has no
// other holder, so it is destroyed once, not leaked.
void test_a_buffer_whose_count_cannot_be_written_is_destroyed_not_leaked() {
    Make m;
    m.fe.deny_base = 0x04000000u;   // the first object the fake engine makes is the buffer
    m.fe.deny_len = 0x10u;
    TK_CHECK(m.run() == DirectRefusal::BufferNotWritable);
    TK_CHECK_EQ(m.held(), 0u);
    TK_CHECK(m.fd.nothing_leaked());
    TK_CHECK_EQ(m.fd.times_destroyed(m.fd.last_buffer), 1);
    for (const std::string& line : m.fd.log) {
        TK_CHECK(line != "manager" && line != "factory");
    }
}

// A table pointer of 0 (the width table's word, +0x54) is a shape refusal, with the buffer released and nothing read through
// address 0.
void test_a_buffer_whose_width_table_pointer_is_null_is_a_shape_refusal() {
    Make m;
    m.fd.wtab_null = true;
    TK_CHECK(m.run() == DirectRefusal::BufferShape);
    TK_CHECK(m.fd.nothing_leaked());
    TK_CHECK_EQ(m.held(), 0u);
}

void test_a_holder_that_cannot_be_written_is_refused_before_anything_is_made() {
    Make m;
    m.fe.deny_base = kHolder;
    m.fe.deny_len = 0x20;
    expect_refused(m, DirectRefusal::HolderUnreadable, 0u);
    TK_CHECK(m.fd.log.empty());
    Make z;
    TK_CHECK(direct_make(z.fd.calls(), z.fe.memory(), z.fe.writer(), 0u, z.plan) == DirectRefusal::HolderUnreadable);
    Make u;   // unaligned holder word
    TK_CHECK(direct_make(u.fd.calls(), u.fe.memory(), u.fe.writer(), kHolder + 1, u.plan) == DirectRefusal::HolderUnreadable);
}

void test_a_plan_whose_bytes_are_less_than_the_buffers_is_refused_and_released() {
    Make m;
    m.plan.bytes = 4096u * 32u * 3u;   // the plan says 3 bytes a texel, the engine made 4
    TK_CHECK(m.run() == DirectRefusal::BufferShape);
    TK_CHECK(m.fd.nothing_leaked());
}

void test_refusal_words_are_distinct_and_lower_case() {
    const DirectRefusal all[] = {DirectRefusal::None,          DirectRefusal::HolderUnreadable,  DirectRefusal::NoAddressSpace,
                                 DirectRefusal::AllocFailed,   DirectRefusal::ConstructFailed,   DirectRefusal::BufferShape,
                                 DirectRefusal::BufferNotWritable, DirectRefusal::ManagerNull,   DirectRefusal::TextureFailed,
                                 DirectRefusal::TextureKind};
    for (size_t i = 0; i < sizeof all / sizeof all[0]; ++i) {
        for (const char* p = direct_refusal_word(all[i]); *p != '\0'; ++p) {
            TK_CHECK((*p >= 'a' && *p <= 'z') || *p == '-');
        }
        for (size_t j = i + 1; j < sizeof all / sizeof all[0]; ++j) {
            TK_CHECK(strcmp(direct_refusal_word(all[i]), direct_refusal_word(all[j])) != 0);
        }
    }
}

}  // namespace

void run_direct_create_tests() {
    TK_RUN(test_follow_reads_every_operand_and_the_function_addresses_are_the_verified_windows);
    TK_RUN(test_a_window_of_the_set_that_is_not_verified_is_a_named_refusal);
    TK_RUN(test_an_unreadable_or_short_window_is_refused_and_the_output_is_untouched);
    TK_RUN(test_an_operand_that_is_not_all_wildcard_in_the_mask_is_refused);
    TK_RUN(test_an_absolute_operand_outside_the_image_is_refused);
    TK_RUN(test_a_call_target_that_is_not_its_verified_window_is_refused);
    TK_RUN(test_the_two_windows_that_name_the_allocation_routine_must_agree);
    TK_RUN(test_the_terrain_global_of_the_create_must_be_the_fill_windows);
    TK_RUN(test_a_relative_target_is_decoded_with_a_negative_displacement_and_wraps_modulo_2_32);
    TK_RUN(test_every_operand_offset_is_a_four_byte_wildcard_run_in_the_committed_mask);
    TK_RUN(test_follow_words_are_distinct_and_lower_case);
    TK_RUN(test_a_direct_make_calls_the_engine_in_the_create_tails_order_with_its_arguments);
    TK_RUN(test_a_direct_make_leaves_the_counts_flags_and_pixels_the_engines_create_leaves);
    TK_RUN(test_a_three_byte_buffer_is_cleared_to_exactly_its_own_size);
    TK_RUN(test_the_old_texture_is_released_once_and_destroyed_at_zero);
    TK_RUN(test_two_creates_in_a_row_release_the_first_texture);
    TK_RUN(test_no_address_space_is_refused_before_anything_is_made);
    TK_RUN(test_an_allocation_that_fails_is_refused_and_nothing_else_is_called);
    TK_RUN(test_a_constructor_that_does_not_return_the_object_is_refused);
    TK_RUN(test_every_way_the_buffer_can_be_the_wrong_shape_is_refused_and_released);
    TK_RUN(test_a_buffer_whose_pixels_cannot_be_written_is_refused_and_released);
    TK_RUN(test_a_texture_manager_that_is_null_is_refused_and_the_buffer_released);
    TK_RUN(test_a_factory_that_returns_null_is_a_refusal_not_a_crash_and_the_holder_keeps_its_texture);
    TK_RUN(test_an_object_that_is_not_a_texture_is_refused_and_both_objects_released);
    TK_RUN(test_a_buffer_whose_count_cannot_be_written_is_destroyed_not_leaked);
    TK_RUN(test_a_buffer_whose_width_table_pointer_is_null_is_a_shape_refusal);
    TK_RUN(test_a_holder_that_cannot_be_written_is_refused_before_anything_is_made);
    TK_RUN(test_a_plan_whose_bytes_are_less_than_the_buffers_is_refused_and_released);
    TK_RUN(test_refusal_words_are_distinct_and_lower_case);
}

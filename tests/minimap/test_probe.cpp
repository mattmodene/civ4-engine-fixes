// tests/minimap/test_probe.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the test-build-only Steam probe (modules/minimap/core/probe.h) over a
//          fake engine image: the `.text` section is found from the PE headers (and every malformed header is refused), the
//          scan asks the matcher about every offset of the section and only those, counts the hits and keeps the first, a
//          window longer than the section is not asked, and the call edges are followed from windows that matched exactly
//          once, with `same` true only when the target is the address the other window matched at. Built with
//          CIV4CEF_TEST_BUILD, as no release is.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <string.h>

#include <vector>

#include "modules/minimap/core/probe.h"
#include "tests/minimap/fake_engine.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef::minimap;
using civml::TextRange;   // the shared `.text` finder's range (vendor/loader/lib/fixkit/pe_text.h)
using namespace fakeeng;

namespace {

constexpr uint32_t kBase = 0x400000u;

// A minimal PE image: DOS header, PE header, optional header of 0xe0 bytes, then the section table.
void put16(FakeEngine& fe, uint32_t at, uint32_t v) { fe.at(at, 2)[0] = static_cast<uint8_t>(v); fe.at(at, 2)[1] = static_cast<uint8_t>(v >> 8); }

void make_image(FakeEngine& fe, uint32_t text_rva, uint32_t text_size, uint32_t pe = 0x80) {
    fe.map(kBase, 0x400);
    fe.at(kBase, 2)[0] = 'M';
    fe.at(kBase, 2)[1] = 'Z';
    fe.put32(kBase + 0x3c, pe);
    uint8_t* h = fe.at(kBase + pe, 4);
    h[0] = 'P';
    h[1] = 'E';
    put16(fe, kBase + pe + 6, 2);          // sections
    put16(fe, kBase + pe + 20, 0xe0);      // optional header size
    const uint32_t table = kBase + pe + 24 + 0xe0;
    memcpy(fe.at(table, 8), ".rdata\0\0", 8);
    memcpy(fe.at(table + 40, 8), ".text\0\0\0", 8);
    fe.put32(table + 40 + 8, text_size);
    fe.put32(table + 40 + 12, text_rva);
}

void test_the_text_section_is_found_from_the_pe_headers() {
    FakeEngine fe;
    make_image(fe, 0x1000, 0x5000);
    TextRange t = {};
    TK_CHECK(find_text_section(fe.memory(), kBase, 0x10000, &t));
    TK_CHECK_EQ(t.rva, 0x1000u);
    TK_CHECK_EQ(t.size, 0x5000u);
}

void test_every_malformed_header_is_refused_and_the_output_untouched() {
    TextRange before = {7, 9};
    { FakeEngine fe; TextRange t = before; TK_CHECK(!find_text_section(fe.memory(), kBase, 0x10000, &t)); TK_CHECK_EQ(t.rva, 7u); }  // unmapped
    { FakeEngine fe; make_image(fe, 0x1000, 0x5000); fe.at(kBase, 2)[0] = 'X'; TextRange t = before; TK_CHECK(!find_text_section(fe.memory(), kBase, 0x10000, &t)); }
    { FakeEngine fe; make_image(fe, 0x1000, 0x5000); fe.put32(kBase + 0x3c, 0x10); TextRange t = before; TK_CHECK(!find_text_section(fe.memory(), kBase, 0x10000, &t)); }
    { FakeEngine fe; make_image(fe, 0x1000, 0x5000); fe.put32(kBase + 0x3c, 0x2000); TextRange t = before; TK_CHECK(!find_text_section(fe.memory(), kBase, 0x10000, &t)); }
    { FakeEngine fe; make_image(fe, 0x1000, 0x5000); fe.at(kBase + 0x80, 2)[1] = 'X'; TextRange t = before; TK_CHECK(!find_text_section(fe.memory(), kBase, 0x10000, &t)); }
    { FakeEngine fe; make_image(fe, 0x1000, 0x5000); put16(fe, kBase + 0x80 + 6, 0); TextRange t = before; TK_CHECK(!find_text_section(fe.memory(), kBase, 0x10000, &t)); }
    { FakeEngine fe; make_image(fe, 0x1000, 0x5000); put16(fe, kBase + 0x80 + 6, 200); TextRange t = before; TK_CHECK(!find_text_section(fe.memory(), kBase, 0x10000, &t)); }
    { FakeEngine fe; make_image(fe, 0x1000, 0x5000); TextRange t = before; TK_CHECK(!find_text_section(fe.memory(), kBase, 0x5000, &t)); }  // ends past the image
    { FakeEngine fe; make_image(fe, 0x1000, 0); TextRange t = before; TK_CHECK(!find_text_section(fe.memory(), kBase, 0x10000, &t)); }
    { FakeEngine fe; make_image(fe, 0, 0x100); TextRange t = before; TK_CHECK(!find_text_section(fe.memory(), kBase, 0x10000, &t)); }
    { FakeEngine fe; make_image(fe, 0x1000, 0x5000); fe.at(kBase + 0x80 + 24 + 0xe0 + 40 + 1, 1)[0] = 'T'; TextRange t = before; TK_CHECK(!find_text_section(fe.memory(), kBase, 0x10000, &t)); }  // no .text
    { FakeEngine fe; make_image(fe, 0x1000, 0x5000); fe.resize(kBase, 0x80 + 24 + 0xe0 + 40); TextRange t = before; TK_CHECK(!find_text_section(fe.memory(), kBase, 0x10000, &t)); }  // table cut
}

void test_the_section_count_limit_is_96_inclusive() {
    for (uint32_t n : {95u, 96u, 97u}) {
        FakeEngine fe;
        make_image(fe, 0x1000, 0x5000);
        fe.resize(kBase, 0x80 + 24 + 0xe0 + 40 * 100);
        // The table of 96 headers: .text is the second, the rest are other names; the count is what is tested.
        put16(fe, kBase + 0x80 + 6, n);
        TextRange t = {};
        const bool found = find_text_section(fe.memory(), kBase, 0x10000, &t);
        TK_CHECK_EQ(found ? 1 : 0, n <= 96u ? 1 : 0);
    }
}

struct Matcher {
    std::vector<uint32_t> asked;
    std::vector<uint32_t> hits;
    static bool fn(void* c, const CivmlWindow&, uint32_t rva) {
        Matcher* m = static_cast<Matcher*>(c);
        m->asked.push_back(rva);
        for (uint32_t h : m->hits) {
            if (h == rva) {
                return true;
            }
        }
        return false;
    }
};

void test_the_scan_asks_every_offset_where_the_window_fits_and_counts_the_hits() {
    Matcher m;
    m.hits = {0x1010, 0x1020, 0x1030};
    CivmlWindow w = {};
    w.length = 16;
    const ProbeHit h = probe_scan({&Matcher::fn, &m}, w, {0x1000, 0x40});
    TK_CHECK_EQ(h.count, 3u);
    TK_CHECK_EQ(h.first_rva, 0x1010u);
    TK_CHECK_EQ(m.asked.size(), 0x40u - 16u + 1u);       // 0x1000 .. 0x1030 inclusive
    TK_CHECK_EQ(m.asked.front(), 0x1000u);
    TK_CHECK_EQ(m.asked.back(), 0x1030u);
}

struct Progress {
    std::vector<uint32_t> percents;
    std::vector<size_t>   asked_at;   // how many offsets had been asked when each report came
    Matcher*              m = nullptr;
    static void fn(void* c, uint32_t percent) {
        Progress* p = static_cast<Progress*>(c);
        p->percents.push_back(percent);
        p->asked_at.push_back(p->m->asked.size());
    }
};

// A scan reports 10, 20, ... 90 percent, each when that tenth of its offsets has been asked, and never 100; a scan of fewer than
// ten offsets is silent; with no callback set nothing is called.
void test_a_scan_reports_each_tenth_and_never_the_end() {
    Matcher m;
    Progress p;
    p.m = &m;
    CivmlWindow w = {};
    w.length = 16;
    // Offsets: text size 0x73 - 16 + 1 = 100 offsets, a tenth is 10. One context serves both callbacks.
    struct Ctx {
        Matcher*  m;
        Progress* p;
        static bool hit(void* c, const CivmlWindow& win, uint32_t rva) { return Matcher::fn(static_cast<Ctx*>(c)->m, win, rva); }
        static void prog(void* c, uint32_t percent) { Progress::fn(static_cast<Ctx*>(c)->p, percent); }
    } ctx = {&m, &p};
    const ProbeHit h = probe_scan({&Ctx::hit, &ctx, &Ctx::prog}, w, {0x1000, 0x73});
    TK_CHECK_EQ(h.count, 0u);
    TK_CHECK_EQ(m.asked.size(), 100u);
    const uint32_t want[9] = {10, 20, 30, 40, 50, 60, 70, 80, 90};
    TK_CHECK_EQ(p.percents.size(), 9u);
    for (size_t i = 0; i < p.percents.size() && i < 9; ++i) {
        TK_CHECK_EQ(p.percents[i], want[i]);
        TK_CHECK_EQ(p.asked_at[i], (i + 1) * 10u);
    }
    // Fewer than ten offsets: no report. Exactly ten: one offset a tenth, nine reports.
    Matcher n;
    Progress q;
    q.m = &n;
    Ctx c2 = {&n, &q};
    w.length = 16;
    probe_scan({&Ctx::hit, &c2, &Ctx::prog}, w, {0x1000, 16 + 8});   // 9 offsets
    TK_CHECK(q.percents.empty());
    probe_scan({&Ctx::hit, &c2, &Ctx::prog}, w, {0x1000, 16 + 9});   // 10 offsets
    TK_CHECK_EQ(q.percents.size(), 9u);
    // A scan with no callback is as before.
    Matcher z;
    probe_scan({&Matcher::fn, &z}, w, {0x1000, 0x73});
    TK_CHECK_EQ(z.asked.size(), 100u);
}

// A stride asks only the multiples of it (in rva) where the window fits, from the first multiple at or above the section, and
// reports its tenths over the offsets it will ask.
void test_a_stride_asks_only_the_multiples_where_the_window_fits() {
    Matcher m;
    m.hits = {0x1030, 0x1048};   // one aligned, one not
    CivmlWindow w = {};
    w.length = 16;
    const ProbeHit h = probe_scan({&Matcher::fn, &m}, w, {0x1004, 0x100}, 16);
    // The section is 0x1004 .. 0x1103; the window fits from 0x1004 to 0x10f4; the multiples of 16 are 0x1010 .. 0x10f0.
    TK_CHECK_EQ(m.asked.size(), 15u);
    TK_CHECK_EQ(m.asked.front(), 0x1010u);
    TK_CHECK_EQ(m.asked.back(), 0x10f0u);
    for (uint32_t rva : m.asked) {
        TK_CHECK_EQ(rva % 16u, 0u);
    }
    TK_CHECK_EQ(h.count, 1u);
    TK_CHECK_EQ(h.first_rva, 0x1030u);
    // A stride of 0 is 1; a section that holds no multiple asks nothing; one multiple asks once.
    Matcher z;
    probe_scan({&Matcher::fn, &z}, w, {0x1004, 0x20}, 0);
    TK_CHECK_EQ(z.asked.size(), 0x20u - 16u + 1u);
    Matcher none;
    probe_scan({&Matcher::fn, &none}, w, {0x1001, 0x18}, 16);   // fits at 0x1001 .. 0x1009: no multiple of 16
    TK_CHECK(none.asked.empty());
    Matcher one;
    probe_scan({&Matcher::fn, &one}, w, {0x1001, 0x28}, 16);    // fits at 0x1001 .. 0x1019: 0x1010 only
    TK_CHECK_EQ(one.asked.size(), 1u);
    TK_CHECK_EQ(one.asked.front(), 0x1010u);
    // To the top of the address space the multiples do not wrap.
    Matcher top;
    w.length = 2;
    probe_scan({&Matcher::fn, &top}, w, {0xFFFFFFF0u, 0x10}, 8);   // fits at 0xFFFFFFF0 .. 0xFFFFFFFE: 0xFFFFFFF0 and 0xFFFFFFF8
    TK_CHECK_EQ(top.asked.size(), 2u);
    TK_CHECK_EQ(top.asked.back(), 0xFFFFFFF8u);
}

void test_progress_counts_the_offsets_a_stride_asks() {
    Matcher m;
    Progress p;
    p.m = &m;
    struct Ctx {
        Matcher*  m;
        Progress* p;
        static bool hit(void* c, const CivmlWindow& win, uint32_t rva) { return Matcher::fn(static_cast<Ctx*>(c)->m, win, rva); }
        static void prog(void* c, uint32_t percent) { Progress::fn(static_cast<Ctx*>(c)->p, percent); }
    } ctx = {&m, &p};
    CivmlWindow w = {};
    w.length = 16;
    probe_scan({&Ctx::hit, &ctx, &Ctx::prog}, w, {0x1000, 16 + 16 * 99 + 1}, 16);   // 100 multiples asked
    TK_CHECK_EQ(m.asked.size(), 100u);
    TK_CHECK_EQ(p.percents.size(), 9u);
    TK_CHECK_EQ(p.asked_at[0], 10u);
    TK_CHECK_EQ(p.asked_at[8], 90u);
}

void test_an_in_function_window_is_anchored_to_the_published_window_of_its_function() {
    uint32_t at = 0;
    // A window 0xFC after its anchor in the reference build is 0xFC after the anchor here.
    TK_CHECK(probe_anchored_rva(0x7a18c, 0x7a090, 0x7a430, &at));
    TK_CHECK_EQ(at, 0x7a52cu);
    TK_CHECK(probe_anchored_rva(0x79e3c, 0x79bb0, 0x79f50, &at));   // a distance of 0x28c
    TK_CHECK_EQ(at, 0x7a1dcu);
    TK_CHECK(probe_anchored_rva(0x100, 0x200, 0x300, &at));         // the window before its anchor
    TK_CHECK_EQ(at, 0x200u);
    TK_CHECK(!probe_anchored_rva(0x100, 0x200, 0x50, &at));         // before the start of the image
    TK_CHECK(!probe_anchored_rva(0xFFFFFFF0u, 0, 0x100, &at));      // past the top
    TK_CHECK(!probe_anchored_rva(1, 0, 0, nullptr));
    uint32_t anchored = 0;
    for (uint32_t i = 0; i < kProbeWindows; ++i) {
        const char* a = probe_anchor_name(i);
        if (a != nullptr) {
            ++anchored;
            TK_CHECK(i == 0 || i == 6);
            TK_CHECK(strlen(a) > 0);
        }
    }
    TK_CHECK_EQ(anchored, 2u);
    TK_CHECK(probe_anchor_name(kProbeWindows) == nullptr);
}

void test_a_window_that_just_fits_is_asked_once_and_a_longer_one_never() {
    Matcher m;
    CivmlWindow w = {};
    w.length = 0x40;
    TK_CHECK_EQ(probe_scan({&Matcher::fn, &m}, w, {0x2000, 0x40}).count, 0u);
    TK_CHECK_EQ(m.asked.size(), 1u);
    Matcher n;
    w.length = 0x41;
    probe_scan({&Matcher::fn, &n}, w, {0x2000, 0x40});
    TK_CHECK(n.asked.empty());
    Matcher z;
    w.length = 0;
    probe_scan({&Matcher::fn, &z}, w, {0x2000, 0x40});
    TK_CHECK(z.asked.empty());
    CivmlWindow ok = {};
    ok.length = 4;
    TK_CHECK_EQ(probe_scan({nullptr, nullptr}, ok, {0x2000, 0x40}).count, 0u);
}

void test_a_scan_to_the_top_of_the_address_space_does_not_wrap() {
    Matcher m;
    CivmlWindow w = {};
    w.length = 2;
    probe_scan({&Matcher::fn, &m}, w, {0xFFFFFFF0u, 0x10});   // the last offset is 0xFFFFFFFE: the loop ends there
    TK_CHECK_EQ(m.asked.size(), 15u);
}

struct Edges {
    FakeEngine fe;
    std::vector<uint8_t> mask0, mask6;
    CivmlWindow w0 = {}, w6 = {};
    const CivmlWindow* windows[kProbeWindows] = {};
    ProbeHit hits[kProbeWindows] = {};
    ProbeEdgeResult res[kProbeEdgeCount] = {};
    Edges() {
        mask0.assign(0x100, 0xFF);
        mask6.assign(0x120, 0xFF);
        for (uint32_t k = 0; k < 4; ++k) {
            mask0[0x11 + k] = 0;   // the allocation operand of the create tail (kTailAlloc)
            mask0[0x36 + k] = 0;   // the constructor (kTailCtor)
            mask6[0x23 + k] = 0;   // the builder call
        }
        w0.mask = mask0.data(); w0.length = 0x100;
        w6.mask = mask6.data(); w6.length = 0x120;
        fe.map(kBase + 0x2000, 0x100);
        fe.map(kBase + 0x3000, 0x120);
        // tail at 0x2000 calls a constructor at 0x4000 and an allocation at 0x4800; fill-sampler-call at 0x3000 calls a builder at 0x5000.
        fe.put32(kBase + 0x2000 + 0x36, 0x4000 - (0x2000 + 0x36 + 4));
        fe.put32(kBase + 0x2000 + 0x11, 0x4800 - (0x2000 + 0x11 + 4));
        fe.put32(kBase + 0x3000 + 0x23, 0x5000 - (0x3000 + 0x23 + 4));
        windows[0] = &w0;
        windows[6] = &w6;
        hits[0] = {1, 0x2000};
        hits[2] = {1, 0x4000};
        hits[6] = {1, 0x3000};
        hits[8] = {1, 0x5000};
    }
    void run() { probe_follow(fe.memory(), kBase, windows, hits, res); }
};

void test_edges_are_followed_from_windows_that_matched_once_and_agree_with_the_other_matches() {
    Edges e;
    e.run();
    const ProbeEdge* edges = probe_edges();
    for (uint32_t i = 0; i < kProbeEdgeCount; ++i) {
        if (edges[i].from == 0 && edges[i].offset == 0x36) {   // tail -> constructor
            TK_CHECK(e.res[i].read);
            TK_CHECK_EQ(e.res[i].target, kBase + 0x4000);
            TK_CHECK(e.res[i].same);
        } else if (edges[i].from == 0 && edges[i].offset == 0x11) {   // tail -> allocation: no window, so never "same"
            TK_CHECK(e.res[i].read);
            TK_CHECK_EQ(e.res[i].target, kBase + 0x4800);
            TK_CHECK(!e.res[i].same);
        } else if (edges[i].from == 6 && edges[i].offset == 0x23) {   // call window -> builder
            TK_CHECK(e.res[i].read);
            TK_CHECK(e.res[i].same);
        }
    }
}

void test_a_target_that_is_not_where_the_other_window_matched_is_not_the_same() {
    Edges e;
    e.hits[2].first_rva = 0x4010;
    e.run();
    for (uint32_t i = 0; i < kProbeEdgeCount; ++i) {
        if (probe_edges()[i].from == 0 && probe_edges()[i].offset == 0x36) {
            TK_CHECK(e.res[i].read && !e.res[i].same);
        }
    }
}

void test_a_window_that_matched_zero_or_twice_or_whose_operand_is_not_a_wildcard_is_not_followed() {
    Edges a;
    a.hits[0].count = 0;
    a.run();
    Edges b;
    b.hits[0].count = 2;
    b.run();
    Edges c;
    c.mask0[0x36 + 1] = 0xFF;
    c.run();
    for (uint32_t i = 0; i < kProbeEdgeCount; ++i) {
        const ProbeEdge& ed = probe_edges()[i];
        if (ed.from == 0) {
            TK_CHECK(!a.res[i].read);
            TK_CHECK(!b.res[i].read);
        }
        if (ed.from == 0 && ed.offset == 0x36) {
            TK_CHECK(!c.res[i].read);
        }
        if (ed.from == 6 && ed.offset == 0x23) {
            TK_CHECK(a.res[i].read);   // the other window's edge is unaffected
        }
    }
}

void test_the_edge_and_window_tables_are_consistent() {
    for (uint32_t i = 0; i < kProbeEdgeCount; ++i) {
        const ProbeEdge& e = probe_edges()[i];
        TK_CHECK(e.from < kProbeWindows);
        TK_CHECK(e.to < static_cast<int32_t>(kProbeWindows));
        TK_CHECK(e.name != nullptr && strlen(e.name) > 0);
    }
    for (uint32_t i = 0; i < kProbeWindows; ++i) {
        TK_CHECK(strlen(probe_window_name(i)) > 0);
        for (uint32_t j = i + 1; j < kProbeWindows; ++j) {
            TK_CHECK(strcmp(probe_window_name(i), probe_window_name(j)) != 0);
        }
    }
    TK_CHECK(strlen(probe_window_name(kProbeWindows)) == 0);
}

}  // namespace

int main() {
    TK_RUN(test_the_text_section_is_found_from_the_pe_headers);
    TK_RUN(test_every_malformed_header_is_refused_and_the_output_untouched);
    TK_RUN(test_the_section_count_limit_is_96_inclusive);
    TK_RUN(test_the_scan_asks_every_offset_where_the_window_fits_and_counts_the_hits);
    TK_RUN(test_a_scan_reports_each_tenth_and_never_the_end);
    TK_RUN(test_a_stride_asks_only_the_multiples_where_the_window_fits);
    TK_RUN(test_progress_counts_the_offsets_a_stride_asks);
    TK_RUN(test_an_in_function_window_is_anchored_to_the_published_window_of_its_function);
    TK_RUN(test_a_window_that_just_fits_is_asked_once_and_a_longer_one_never);
    TK_RUN(test_a_scan_to_the_top_of_the_address_space_does_not_wrap);
    TK_RUN(test_edges_are_followed_from_windows_that_matched_once_and_agree_with_the_other_matches);
    TK_RUN(test_a_target_that_is_not_where_the_other_window_matched_is_not_the_same);
    TK_RUN(test_a_window_that_matched_zero_or_twice_or_whose_operand_is_not_a_wildcard_is_not_followed);
    TK_RUN(test_the_edge_and_window_tables_are_consistent);
    return tk_finish();
}

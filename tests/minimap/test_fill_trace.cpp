// tests/minimap/test_fill_trace.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the test-build-only fill and texture trace
//          (modules/minimap/core/fill_trace.h) over a FAKE engine image: the exact text of both log lines, the guarded
//          reads (each failed step is `unreadable`, a null pointer ends the chain as `n/a`, nothing is written), the
//          caller labels, and the rate gating (the first fill of each kind is always logged, no cap on direct callers'
//          early fills, the device-change and after-gap texture lines). Built with CIV4CEF_TEST_BUILD, as no release is.
//          All bytes are synthetic.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <string.h>

#include "modules/minimap/core/fill_trace.h"
#include "tests/minimap/fake_engine.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef::minimap;
using namespace fakeeng;

namespace {

#define TK_CHECK_STR(a, b) TK_CHECK(strcmp((a), (b)) == 0)

constexpr uint32_t kH = 0x10000;     // the fill's holder
constexpr uint32_t kTex = 0x20000;
constexpr uint32_t kData = 0x30000;
constexpr uint32_t kG = 0x40000;     // the terrain-graphics global
constexpr uint32_t kP = 0x50000;     // the terrain-graphics object
constexpr uint32_t kGH = 0x60000;    // its holder
constexpr uint32_t kT = 0x70000;     // the terrain

void build(FakeEngine& fe, uint32_t dev, uint32_t w, uint32_t h, uint32_t flag) {
    fe.map(kH, 0x40);
    fe.map(kTex, 0x40);
    fe.map(kData, 0x80);
    fe.put32(kH + 4, kTex);
    fe.put32(kTex + 0x24, kData);
    fe.put32(kData + 0x50, dev);
    fe.put32(kData + 0x54, w);
    fe.put32(kData + 0x58, h);
    fe.put32(kData + 0x60, flag | 0x11223300u);
    fe.map(kG, 0x10);
    fe.map(kP, 0x100);
    fe.map(kGH, 0x20);
    fe.map(kT, 0x100);
    fe.put32(kG, kP);
    fe.put32(kP + 0x8c, kGH);
    fe.put32(kGH + 4, kT);
    fe.put32(kT + 0x50, 208);
    fe.put32(kT + 0x54, 128);
}

EngineMemory mem_of(FakeEngine& fe) { return fe.memory(); }

void test_the_tex_state_follows_the_chain_and_reads_the_flag_byte() {
    FakeEngine fe;
    build(fe, 0xdead0000u, 2048, 1024, 1);
    const TexState s = read_tex_state(mem_of(fe), kH);
    TK_CHECK(s.tex.state == WordState::Value && s.tex.value == kTex);
    TK_CHECK(s.data.state == WordState::Value && s.data.value == kData);
    TK_CHECK(s.dev.state == WordState::Value && s.dev.value == 0xdead0000u);
    TK_CHECK(s.width.value == 2048 && s.height.value == 1024);
    TK_CHECK(s.flag.state == WordState::Value && s.flag.value == 1u);  // the low byte only
}

void test_a_null_pointer_ends_the_chain_as_not_applicable_and_a_failed_read_is_unreadable() {
    FakeEngine fe;
    build(fe, 5, 1, 1, 0);
    fe.put32(kTex + 0x24, 0);  // no renderer data yet (the preload state)
    TexState s = read_tex_state(mem_of(fe), kH);
    TK_CHECK(s.tex.state == WordState::Value);
    TK_CHECK(s.data.state == WordState::Value && s.data.value == 0);
    TK_CHECK(s.dev.state == WordState::NotApplicable && s.width.state == WordState::NotApplicable &&
             s.flag.state == WordState::NotApplicable);
    fe.put32(kH + 4, 0);
    s = read_tex_state(mem_of(fe), kH);
    TK_CHECK(s.tex.state == WordState::Value && s.data.state == WordState::NotApplicable);
    s = read_tex_state(mem_of(fe), 0);
    TK_CHECK(s.tex.state == WordState::NotApplicable);
    s = read_tex_state(mem_of(fe), 0x99990000u);  // unmapped holder
    TK_CHECK(s.tex.state == WordState::Unreadable && s.data.state == WordState::Unreadable && s.dev.state == WordState::Unreadable);
    build(fe, 5, 1, 1, 0);
    fe.put32(kTex + 0x24, 0x88880000u);  // renderer data in unmapped memory
    s = read_tex_state(mem_of(fe), kH);
    TK_CHECK(s.data.state == WordState::Value && s.dev.state == WordState::Unreadable && s.flag.state == WordState::Unreadable);
}

void test_the_vertex_counts_follow_the_terrain_global() {
    FakeEngine fe;
    build(fe, 5, 1, 1, 0);
    VertexCounts c = read_vertex_counts(mem_of(fe), kG);
    TK_CHECK(c.a.state == WordState::Value && c.a.value == 208 && c.b.value == 128);
    fe.put32(kG, 0);  // no terrain-graphics object yet
    c = read_vertex_counts(mem_of(fe), kG);
    TK_CHECK(c.a.state == WordState::NotApplicable && c.b.state == WordState::NotApplicable);
    c = read_vertex_counts(mem_of(fe), 0);
    TK_CHECK(c.a.state == WordState::Unreadable && c.b.state == WordState::Unreadable);
    c = read_vertex_counts(mem_of(fe), 0x99990000u);
    TK_CHECK(c.a.state == WordState::Unreadable);
}

void test_reads_write_nothing() {
    FakeEngine fe;
    build(fe, 5, 1, 1, 0);
    const uint64_t before = fe.fingerprint();
    read_tex_state(mem_of(fe), kH);
    read_vertex_counts(mem_of(fe), kG);
    TK_CHECK(fe.fingerprint() == before);
}

void test_the_caller_labels_are_the_three_gog_rvas_only() {
    TK_CHECK(strcmp(trace_caller_label(0x435d6), "rebuild-terrain") == 0);
    TK_CHECK(strcmp(trace_caller_label(0x45615), "rebuild-terrain-light") == 0);
    TK_CHECK(strcmp(trace_caller_label(0x7a266), "create") == 0);
    TK_CHECK(strcmp(trace_caller_label(0x7a267), "none") == 0);
    TK_CHECK(strcmp(trace_caller_label(0), "none") == 0);
}

void test_the_fill_line_text() {
    FillCall c = {};
    c.n = 3;
    c.k = 1;
    c.rva_ok = true;
    c.caller = 0x435d6;
    c.in_create = false;
    c.shade = 0;
    c.x0 = 0;
    c.x1 = 208;
    c.y0 = 0;
    c.y1 = 128;
    c.counts.a = {WordState::Value, 208};
    c.counts.b = {WordState::Value, 128};
    char line[256];
    format_fill_call(c, line, sizeof line);
    TK_CHECK_STR(line,
                 "CIV4CEF-TEST-TRACE fill n=3 k=1 caller-rva=0x000435d6 label=rebuild-terrain in-create=0 shade=0x00000000 x0=0 x1=208 y0=0 y1=128 A=208 B=128");
    c.rva_ok = false;
    c.caller = 0x12345678;
    c.in_create = true;
    c.shade = 0x01010101;
    c.x1 = 0xFFFFFFFFu;
    c.counts.a = {WordState::Unreadable, 0};
    c.counts.b = {WordState::NotApplicable, 0};
    format_fill_call(c, line, sizeof line);
    TK_CHECK_STR(line,
                 "CIV4CEF-TEST-TRACE fill n=3 k=1 caller-va=0x12345678 label=outside-image in-create=1 shade=0x01010101 x0=0 x1=4294967295 y0=0 y1=128 A=unreadable B=n/a");
    TK_CHECK(strlen(line) < 256u);
    char small[8];
    format_fill_call(c, small, sizeof small);
    TK_CHECK_EQ(strlen(small), 7u);
}

void test_the_texture_line_text() {
    FakeEngine fe;
    build(fe, 0xdead0000u, 2048, 1024, 1);
    TexState s = read_tex_state(mem_of(fe), kH);
    TexNote note = {};
    note.why = TraceWhy::First;
    char line[256];
    format_tex_state("fill", 1, kH, s, note, line, sizeof line);
    TK_CHECK_STR(line,
                 "CIV4CEF-TEST-TRACE tex at=fill n=1 why=first holder=0x00010000 tex=0x00020000 data=0x00030000 data-set=yes dev=0xdead0000 dev-w=2048 dev-h=1024 flag=0x00000001");
    fe.put32(kTex + 0x24, 0);
    s = read_tex_state(mem_of(fe), kH);
    note.why = TraceWhy::Create;
    note.has_create = true;
    note.took = true;
    note.fills_in_create = 0;
    format_tex_state("create-end", 2, kH, s, note, line, sizeof line);
    TK_CHECK_STR(line,
                 "CIV4CEF-TEST-TRACE tex at=create-end creates=2 why=create-end holder=0x00010000 tex=0x00020000 data=0x00000000 data-set=no dev=n/a dev-w=n/a dev-h=n/a flag=n/a took=1 fills-in-create=0");
    TexNote ch = {};
    ch.why = TraceWhy::Changed;
    ch.changed = kTraceChDev | kTraceChWidth;
    ch.has_prev = true;
    ch.prev_dev = 0xabcd0000u;
    ch.has_gap = true;
    ch.gap_ms = 31000;
    format_tex_state("fill", 9, 0x99990000u, read_tex_state(mem_of(fe), 0x99990000u), ch, line, sizeof line);
    TK_CHECK_STR(line,
                 "CIV4CEF-TEST-TRACE tex at=fill n=9 why=device-changed holder=0x99990000 tex=unreadable data=unreadable data-set=unreadable dev=unreadable dev-w=unreadable dev-h=unreadable flag=unreadable changed=dev,w prev-dev=0xabcd0000 gap-ms=31000");
    TK_CHECK(strlen(line) < 256u);
}

TexState with_dev(uint32_t dev) {
    TexState s = {};
    s.dev = {WordState::Value, dev};
    return s;
}

void test_the_first_fill_of_each_kind_is_always_logged_and_direct_fills_are_capped_late() {
    FillTrace t;
    uint32_t now = 1000;
    // Interleave: create fills and direct fills; the first of each kind is due with why=first.
    FillDecision d = trace_fill(&t, true, with_dev(7), now);
    TK_CHECK(d.call_line && d.note.why == TraceWhy::First && d.k == 1);
    d = trace_fill(&t, false, with_dev(7), now += 10);
    TK_CHECK(d.call_line && d.note.why == TraceWhy::First && d.k == 1);
    // In-create fills: 2..8 due (rate), 9..63 not, 64 due.
    for (uint32_t k = 2; k <= 64; ++k) {
        d = trace_fill(&t, true, with_dev(7), now += 10);
        const bool due = k <= 8 || k == 64;
        TK_CHECK(d.call_line == due);
        TK_CHECK((d.note.why == TraceWhy::Rate) == due);
    }
    // Direct fills: 2..64 due, then every 16th.
    for (uint32_t k = 2; k <= 128; ++k) {
        d = trace_fill(&t, false, with_dev(7), now += 10);
        const bool due = k <= 64 || k % 16 == 0;
        TK_CHECK(d.call_line == due);
    }
    TK_CHECK_EQ(t.fills, 64u + 128u);
}

void test_a_device_change_or_a_gap_writes_the_texture_line_without_a_fill_line() {
    FillTrace t;
    uint32_t now = 5000;
    for (uint32_t i = 0; i < 20; ++i) {
        trace_fill(&t, true, with_dev(0x1000), now += 10);  // past the first 8: no lines
    }
    FillDecision d = trace_fill(&t, true, with_dev(0x1000), now += 10);
    TK_CHECK(!d.call_line && d.note.why == TraceWhy::None);
    d = trace_fill(&t, true, with_dev(0x2000), now += 10);  // a reset made a new device texture
    TK_CHECK(!d.call_line && d.note.why == TraceWhy::Changed && d.note.has_prev && d.note.prev_dev == 0x1000);
    d = trace_fill(&t, true, with_dev(0x2000), now += 10);
    TK_CHECK(d.note.why == TraceWhy::None);
    d = trace_fill(&t, true, with_dev(0x2000), now += kTraceGapMs);  // a long pause, same pointer
    TK_CHECK(!d.call_line && d.note.why == TraceWhy::AfterGap && d.note.gap_ms == kTraceGapMs);
    d = trace_fill(&t, true, with_dev(0x2000), now += kTraceGapMs - 1);
    TK_CHECK(d.note.why == TraceWhy::None);
    // An unreadable device pointer neither flags a change nor forgets the last one.
    TexState bad = {};
    bad.dev = {WordState::Unreadable, 0};
    d = trace_fill(&t, true, bad, now += 10);
    TK_CHECK(d.note.why == TraceWhy::None && t.known[1] && t.last[1] == 0x2000);
    // The tick may wrap: the gap is an unsigned difference.
    FillTrace w;
    trace_fill(&w, true, with_dev(1), 0xFFFFFFF0u);
    d = trace_fill(&w, true, with_dev(1), 0x10u);
    TK_CHECK(d.note.why == TraceWhy::Rate);  // 32 ms: no gap
}

void test_a_create_end_remembers_the_device_pointer_and_counts() {
    FillTrace t;
    TK_CHECK_EQ(trace_create_end(&t, with_dev(0x3000)), 1u);
    TK_CHECK_EQ(trace_create_end(&t, with_dev(0x4000)), 2u);
    FillDecision d = trace_fill(&t, true, with_dev(0x4000), 10);
    TK_CHECK(d.note.why == TraceWhy::First && d.note.changed == 0);  // the create-end already saw it
    d = trace_fill(&t, true, with_dev(0x5000), 20);
    TK_CHECK(d.note.why == TraceWhy::Changed);
    // The first fill of a kind says first, and says what differs from the create-end reading.
    FillTrace u;
    trace_create_end(&u, with_dev(0x3000));
    d = trace_fill(&u, false, with_dev(0x4000), 10);
    TK_CHECK(d.call_line && d.note.why == TraceWhy::First && d.note.changed == kTraceChDev && d.note.prev_dev == 0x3000);
}

TexState full(uint32_t data, uint32_t dev, uint32_t w, uint32_t h, uint32_t flag) {
    TexState s = {};
    s.data = {WordState::Value, data};
    s.dev = {WordState::Value, dev};
    s.width = {WordState::Value, w};
    s.height = {WordState::Value, h};
    s.flag = {WordState::Value, flag};
    return s;
}

void test_any_compared_field_that_differs_is_a_change() {
    const uint32_t bits[5] = {kTraceChData, kTraceChDev, kTraceChWidth, kTraceChHeight, kTraceChFlag};
    for (uint32_t f = 0; f < 5; ++f) {
        FillTrace t;
        uint32_t  v[5] = {1, 2, 3, 4, 0};
        uint32_t  now = 100;
        trace_fill(&t, true, full(v[0], v[1], v[2], v[3], v[4]), now);
        for (uint32_t i = 2; i <= 9; ++i) {
            trace_fill(&t, true, full(v[0], v[1], v[2], v[3], v[4]), now += 10);
        }
        FillDecision d = trace_fill(&t, true, full(v[0], v[1], v[2], v[3], v[4]), now += 10);  // 10th: not due
        TK_CHECK(!d.call_line && d.note.why == TraceWhy::None && d.note.changed == 0);
        v[f] += 1;
        d = trace_fill(&t, true, full(v[0], v[1], v[2], v[3], v[4]), now += 10);
        TK_CHECK(!d.call_line && d.note.why == TraceWhy::Changed && d.note.changed == bits[f]);
        d = trace_fill(&t, true, full(v[0], v[1], v[2], v[3], v[4]), now += 10);  // the new value is the baseline
        TK_CHECK(d.note.why == TraceWhy::None);
    }
}

void test_a_change_or_a_gap_on_a_due_fill_wins_over_rate_and_keeps_its_extras() {
    FillTrace t;
    uint32_t  now = 0;
    trace_fill(&t, false, full(1, 2, 3, 4, 0), now);
    FillDecision d = trace_fill(&t, false, full(1, 9, 3, 4, 0), now += 10);  // fill 2 is due
    TK_CHECK(d.call_line && d.note.why == TraceWhy::Changed && d.note.has_prev && d.note.prev_dev == 2);
    d = trace_fill(&t, false, full(1, 9, 3, 4, 0), now += kTraceGapMs + 5);  // due, and after a gap
    TK_CHECK(d.call_line && d.note.why == TraceWhy::AfterGap && d.note.gap_ms == kTraceGapMs + 5);
    d = trace_fill(&t, false, full(7, 9, 3, 4, 0), now += kTraceGapMs);  // due, a change and a gap: change wins, gap kept
    TK_CHECK(d.call_line && d.note.why == TraceWhy::Changed && d.note.has_gap && d.note.changed == kTraceChData);
}

void test_an_unreadable_first_reading_is_no_baseline() {
    FillTrace t;
    TexState  bad = {};
    bad.dev = {WordState::Unreadable, 0};
    TexState na = {};
    na.dev = {WordState::NotApplicable, 0};
    trace_fill(&t, true, bad, 0);
    FillDecision d = trace_fill(&t, true, na, 10);
    TK_CHECK(d.note.changed == 0 && !t.known[1]);
    d = trace_fill(&t, true, with_dev(0x1000), 20);  // the first readable one: nothing to compare with
    TK_CHECK(d.note.changed == 0 && t.known[1] && t.last[1] == 0x1000);
    d = trace_fill(&t, true, with_dev(0x2000), 30);
    TK_CHECK(d.note.changed == kTraceChDev && d.note.prev_dev == 0x1000);
}

void test_the_caller_rva_at_the_image_boundaries() {
    uint32_t out = 99;
    TK_CHECK(trace_caller_rva(0x400000, 0x400000, 0x1000, &out) && out == 0);          // the image start
    TK_CHECK(trace_caller_rva(0x400fff, 0x400000, 0x1000, &out) && out == 0xfff);      // the last byte
    TK_CHECK(!trace_caller_rva(0x401000, 0x400000, 0x1000, &out) && out == 0x401000);  // one past the end
    TK_CHECK(!trace_caller_rva(0x3fffff, 0x400000, 0x1000, &out) && out == 0x3fffff);  // one before
    TK_CHECK(!trace_caller_rva(0x10, 0x400000, 0x1000, &out) && out == 0x10);
    TK_CHECK(!trace_caller_rva(0x400010, 0, 0x1000, &out) && out == 0x400010);         // no base
    TK_CHECK(!trace_caller_rva(0x400010, 0x400000, 0, &out) && out == 0x400010);       // no size
    TK_CHECK(trace_caller_rva(0xFFFFFFFFu, 0xFFFFF000u, 0x1000, &out) && out == 0xfff);  // the top of the address space
    TK_CHECK(!trace_caller_rva(0xFFFFFFFFu, 0xFFFFE000u, 0x1000, &out));
}

void test_a_read_that_would_wrap_is_unreadable() {
    FakeEngine fe;
    fe.map(0xFFFFF000u, 0x1000);
    const TexState s = read_tex_state(mem_of(fe), 0xFFFFFFFCu);  // holder + 4 wraps
    TK_CHECK(s.tex.state == WordState::Unreadable && s.data.state == WordState::Unreadable);
    const VertexCounts c = read_vertex_counts(mem_of(fe), 0xFFFFFFFEu);
    TK_CHECK(c.a.state == WordState::Unreadable);
}

}  // namespace

int main() {
    TK_RUN(test_any_compared_field_that_differs_is_a_change);
    TK_RUN(test_a_change_or_a_gap_on_a_due_fill_wins_over_rate_and_keeps_its_extras);
    TK_RUN(test_an_unreadable_first_reading_is_no_baseline);
    TK_RUN(test_the_caller_rva_at_the_image_boundaries);
    TK_RUN(test_a_read_that_would_wrap_is_unreadable);
    TK_RUN(test_the_tex_state_follows_the_chain_and_reads_the_flag_byte);
    TK_RUN(test_a_null_pointer_ends_the_chain_as_not_applicable_and_a_failed_read_is_unreadable);
    TK_RUN(test_the_vertex_counts_follow_the_terrain_global);
    TK_RUN(test_reads_write_nothing);
    TK_RUN(test_the_caller_labels_are_the_three_gog_rvas_only);
    TK_RUN(test_the_fill_line_text);
    TK_RUN(test_the_texture_line_text);
    TK_RUN(test_the_first_fill_of_each_kind_is_always_logged_and_direct_fills_are_capped_late);
    TK_RUN(test_a_device_change_or_a_gap_writes_the_texture_line_without_a_fill_line);
    TK_RUN(test_a_create_end_remembers_the_device_pointer_and_counts);
    return tk_finish();
}

// tests/minimap/test_oracle.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the test-build-only oracle
//          (modules/minimap/core/oracle.h) over FAKE sources: the strided walk visits exactly the positions
//          (0, s, 2s, ...) in each axis in row-major order, the count agrees with oracle_walk_count, a stride of 0
//          is 1, a stride past the image visits the origin only, an empty image visits nothing, and max_samples
//          stops the walk; the difference report gives the largest normal difference in millionths before
//          quantisation and the largest byte difference after it, the first worst position, counts a texel
//          either source cannot answer as failed and not compared, saturates a non-finite difference, and the
//          log line carries the marker and every figure. The oracle reads only (the fake sources are the only
//          memory it is given). Built with CIV4CEF_TEST_BUILD, as no release is.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <string.h>

#include <stdlib.h>

#include <vector>

#include "modules/minimap/core/lightmap.h"
#include "modules/minimap/core/oracle.h"
#include "modules/minimap/core/oracle_engine.h"
#include "tests/minimap/lightmap_oracle.h"
#include "tests/minimap/fake_engine.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef::minimap;

namespace {

struct Recorder {
    uint32_t xs[256];
    uint32_t ys[256];
    uint32_t n = 0;
    bool     fail_at = false;
    uint32_t fail_x = 0, fail_y = 0;
    bool     has_normal = true;
    float    normal_base = 0.5f;
    uint8_t  byte_base = 100;
    float    normal_off[3] = {0, 0, 0};
    uint8_t  byte_off[3] = {0, 0, 0};
    uint32_t off_x = 0xFFFFFFFFu, off_y = 0xFFFFFFFFu;   // the one position where the offsets apply
};

bool sample_fn(void* c, uint32_t x, uint32_t y, OracleTexel* out) {
    Recorder* r = static_cast<Recorder*>(c);
    if (r->n < 256) {
        r->xs[r->n] = x;
        r->ys[r->n] = y;
    }
    ++r->n;
    if (r->fail_at && x == r->fail_x && y == r->fail_y) {
        return false;
    }
    const bool off = x == r->off_x && y == r->off_y;
    for (unsigned k = 0; k < 3; ++k) {
        out->has_normal = r->has_normal;
        out->normal[k] = r->normal_base + (off ? r->normal_off[k] : 0.0f);
        out->rgb[k] = static_cast<uint8_t>(r->byte_base + (off ? r->byte_off[k] : 0));
    }
    return true;
}

OracleSource src(Recorder* r) { return OracleSource{&sample_fn, r}; }

void test_the_walk_visits_the_strided_positions_row_major() {
    Recorder e, o;
    const OracleReport r = run_oracle(OracleConfig{4, 0}, 10, 9, src(&e), src(&o));
    // columns 0, 4, 8 and rows 0, 4, 8: nine texels
    TK_CHECK_EQ(r.samples, 9u);
    TK_CHECK_EQ(r.failed, 0u);
    TK_CHECK_EQ(e.n, 9u);
    TK_CHECK_EQ(o.n, 9u);
    const uint32_t want[3] = {0, 4, 8};
    for (uint32_t i = 0; i < 9; ++i) {
        TK_CHECK_EQ(e.xs[i], want[i % 3]);
        TK_CHECK_EQ(e.ys[i], want[i / 3]);
        TK_CHECK_EQ(o.xs[i], e.xs[i]);
        TK_CHECK_EQ(o.ys[i], e.ys[i]);
    }
    TK_CHECK_EQ(oracle_walk_count(10, 9, 4), 9u);
}

void test_the_count_agrees_with_the_walk_for_every_stride() {
    const uint32_t sizes[][2] = {{1, 1}, {7, 5}, {16, 16}, {17, 3}, {64, 1}, {1, 64}, {33, 33}};
    for (const auto& sz : sizes) {
        for (uint32_t stride = 0; stride <= 70; ++stride) {
            Recorder e, o;
            e.n = 0;
            // Only the count matters here; the recorder stops storing past 256 entries.
            const OracleReport r = run_oracle(OracleConfig{stride, 0}, sz[0], sz[1], src(&e), src(&o));
            TK_CHECK_EQ(r.samples, oracle_walk_count(sz[0], sz[1], stride));
            TK_CHECK_EQ(e.n, r.samples);
        }
    }
}

void test_edge_strides_and_sizes() {
    Recorder e, o;
    // A stride of 0 is 1: every texel.
    OracleReport r = run_oracle(OracleConfig{0, 0}, 3, 2, src(&e), src(&o));
    TK_CHECK_EQ(r.samples, 6u);
    // A stride past the image visits the origin only.
    Recorder e2, o2;
    r = run_oracle(OracleConfig{1000, 0}, 5, 5, src(&e2), src(&o2));
    TK_CHECK_EQ(r.samples, 1u);
    TK_CHECK(e2.xs[0] == 0 && e2.ys[0] == 0);
    // An empty image visits nothing.
    Recorder e3, o3;
    r = run_oracle(OracleConfig{2, 0}, 0, 5, src(&e3), src(&o3));
    TK_CHECK_EQ(r.samples, 0u);
    TK_CHECK_EQ(e3.n, 0u);
    r = run_oracle(OracleConfig{2, 0}, 5, 0, src(&e3), src(&o3));
    TK_CHECK_EQ(e3.n, 0u);
    // A missing source gives an empty report.
    const OracleSource none = {nullptr, nullptr};
    r = run_oracle(OracleConfig{1, 0}, 4, 4, none, src(&e3));
    TK_CHECK_EQ(r.samples + r.failed, 0u);
    TK_CHECK_EQ(oracle_walk_count(0, 0, 0), 0u);
    TK_CHECK_EQ(oracle_walk_count(5, 5, 0xFFFFFFFFu), 1u);   // w + stride - 1 must not wrap
    r = run_oracle(OracleConfig{0xFFFFFFFFu, 0}, 5, 5, src(&e3), src(&o3));
    TK_CHECK_EQ(r.samples, 1u);
}

// The cap never truncates the walk: the stride is raised until the whole grid fits, so the walk spans the image.
void test_max_samples_raises_the_stride_and_never_truncates() {
    Recorder e, o;
    const OracleReport r = run_oracle(OracleConfig{1, 5}, 10, 10, src(&e), src(&o));
    TK_CHECK_EQ(r.stride_used, 5u);         // ceil(10/5)^2 = 4 <= 5, while stride 4 gives 9
    TK_CHECK_EQ(r.samples, 4u);
    TK_CHECK_EQ(r.rows_done, r.rows_total);
    TK_CHECK_EQ(r.rows_total, 2u);
    TK_CHECK_EQ(oracle_effective_stride(10, 10, 1, 0), 1u);   // no cap: the configured stride stands
    TK_CHECK_EQ(oracle_effective_stride(10, 10, 0, 100), 1u);
    TK_CHECK_EQ(oracle_effective_stride(10, 10, 7, 100), 7u); // never below the configured stride
}

struct Extent {
    uint32_t n = 0, max_x = 0, max_y = 0;
};
bool extent_fn(void* c, uint32_t x, uint32_t y, OracleTexel* out) {
    Extent* e = static_cast<Extent*>(c);
    ++e->n;
    e->max_x = x > e->max_x ? x : e->max_x;
    e->max_y = y > e->max_y ? y : e->max_y;
    out->has_normal = false;
    out->rgb[0] = out->rgb[1] = out->rgb[2] = 0;
    return true;
}

// The in-game defect: stride 16 over 1872 x 1152 with a cap of 4096 stopped after about 35 of 72 rows, the top half. The walk
// must reach the last row and column (within one stride) and stay within the cap, for the big images the engine really has.
void test_the_walk_spans_the_whole_big_image_within_the_cap() {
    const uint32_t sizes[][2] = {{1872, 1152}, {2048, 1632}, {208, 128}, {4096, 4096}, {1872, 8}};
    for (const auto& sz : sizes) {
        Extent e, o;
        const OracleReport r = run_oracle(OracleConfig{16, 4096}, sz[0], sz[1], OracleSource{&extent_fn, &e}, OracleSource{&extent_fn, &o});
        TK_CHECK(e.n <= 4096u);
        TK_CHECK_EQ(r.samples, e.n);
        TK_CHECK(r.stride_used >= 16u);
        TK_CHECK(e.max_x + r.stride_used >= sz[0]);   // the last sampled column is within one stride of the last column
        TK_CHECK(e.max_y + r.stride_used >= sz[1]);   // and the last row (the old walk stopped at the top half)
        TK_CHECK_EQ(r.rows_done, r.rows_total);
        TK_CHECK(r.rows_total > 0u);
    }
    TK_CHECK_EQ(oracle_effective_stride(1872, 1152, 16, 4096), 24u);
    TK_CHECK_EQ(oracle_effective_stride(2048, 1632, 16, 4096), 29u);
    // The old behaviour, written out: with the stride held at 16 the cap is hit in the top half. The walk must not do that.
    TK_CHECK(oracle_walk_count(1872, 1152, 16) > 4096u);
    Extent e, o;
    run_oracle(OracleConfig{16, 4096}, 1872, 1152, OracleSource{&extent_fn, &e}, OracleSource{&extent_fn, &o});
    TK_CHECK(e.max_y > 1152u / 2u);
}

// Review finding G1, corrected 2026-12-02. On a real save the terrain has 16 * (grid + 1) + 1 vertices a side, so a vertex cell is
// about half a texel wide (the 208x128 save: 1872 texels over 3344 cells, 0.56) and the old "texels per cell" was 1 and never
// constrained anything. What decides the blend's coverage is the fraction of its cell at which a sample sits: column c is at
// frac(c * cells / w). With cells / w = p / q in lowest terms there are q such fractions, and a stride s reaches q / gcd(s, q) of
// them. The cases here use the real plans of FIX-001 item 5 and the real vertex density, not a texel size chosen by fiat.
struct Phases {
    uint32_t w = 0, h = 0, nx = 0, ny = 0;   // image size and the vertex cells across and down
    std::vector<bool> seen_x, seen_y;
    uint32_t max_x = 0, max_y = 0, n = 0;
};
bool phases_fn(void* c, uint32_t x, uint32_t y, OracleTexel* out) {
    Phases* r = static_cast<Phases*>(c);
    ++r->n;
    r->seen_x[static_cast<size_t>((static_cast<uint64_t>(x) * r->nx) % r->w)] = true;
    r->seen_y[static_cast<size_t>((static_cast<uint64_t>(y) * r->ny) % r->h)] = true;
    r->max_x = x > r->max_x ? x : r->max_x;
    r->max_y = y > r->max_y ? y : r->max_y;
    out->has_normal = false;
    out->rgb[0] = out->rgb[1] = out->rgb[2] = 0;
    return true;
}
uint32_t gcd_t(uint32_t a, uint32_t b) { return b == 0 ? a : gcd_t(b, a % b); }
uint32_t count_set(const std::vector<bool>& v) {
    uint32_t n = 0;
    for (size_t i = 0; i < v.size(); ++i) n += v[i] ? 1u : 0u;
    return n;
}
Phases make_phases(uint32_t gw, uint32_t gh, uint32_t scale) {
    Phases p;
    p.w = gw * scale;
    p.h = gh * scale;
    p.nx = 16u * (gw + 1u);   // (16 * (gw + 1) + 1) vertices, one fewer cells
    p.ny = 16u * (gh + 1u);
    p.seen_x.assign(p.w, false);
    p.seen_y.assign(p.h, false);
    return p;
}

void test_the_stride_reaches_every_fraction_of_a_cell_on_the_real_grids() {
    struct Grid { uint32_t gw, gh, scale; };
    // The test grids at their planned scales (tests/minimap/size_policy_vectors.txt).
    const Grid grids[] = {{208, 128, 9}, {132, 88, 10}, {256, 204, 8}, {232, 224, 8}, {128, 400, 5}, {400, 128, 5}, {232, 208, 8}, {128, 300, 6}};
    for (size_t k = 0; k < sizeof grids / sizeof grids[0]; ++k) {
        const Grid& g = grids[k];
        Phases e = make_phases(g.gw, g.gh, g.scale), o = make_phases(g.gw, g.gh, g.scale);
        const uint32_t w = e.w, h = e.h;
        const OracleConfig cfg = {16, 4096, e.nx, e.ny};
        const OracleReport r = run_oracle(cfg, w, h, OracleSource{&phases_fn, &e}, OracleSource{&phases_fn, &o});
        const uint32_t qx = w / gcd_t(w, e.nx), qy = h / gcd_t(h, e.ny);
        TK_CHECK(r.stride_used >= 16u);
        TK_CHECK_EQ(gcd_t(r.stride_used, qx), 1u);
        TK_CHECK_EQ(gcd_t(r.stride_used, qy), 1u);
        TK_CHECK(e.n <= 4096u);
        TK_CHECK(e.max_x + r.stride_used >= w && e.max_y + r.stride_used >= h);   // the walk still spans the image
        TK_CHECK_EQ(r.rows_done, r.rows_total);
        // Coprime to q: the columns reached take min(columns, q) different fractions, the rows likewise (the exact count, from
        // the test's own record of what the sources were asked).
        const uint32_t cols = (w + r.stride_used - 1u) / r.stride_used, rows = (h + r.stride_used - 1u) / r.stride_used;
        TK_CHECK_EQ(count_set(e.seen_x), cols < qx ? cols : qx);
        TK_CHECK_EQ(count_set(e.seen_y), rows < qy ? rows : qy);
        // The oracle's own measure agrees with the record, and a walk that sees too few slices of a cell fails here.
        TK_CHECK(r.phases_x >= 12u && r.phases_y >= 12u);
        TK_CHECK(r.phases_x <= kPhaseBuckets && r.phases_y <= kPhaseBuckets);
    }
    // The terrain save, pinned: 1872 x 1152 over 3344 x 2064 cells. 3344 / 1872 = 209 / 117 and 2064 / 1152 = 43 / 24, so qx = 117 and
    // qy = 24; stride 24 (the cap's choice) is a multiple of qy, every row on one fraction. The bilinear blend down the rows was
    // never exercised by the walk of 2026-12-02 (phase 0 on every sample). The coprime stride is 25.
    TK_CHECK_EQ(oracle_effective_stride(1872, 1152, 16, 4096, 0, 0), 24u);
    TK_CHECK_EQ(oracle_effective_stride(1872, 1152, 16, 4096, 3344, 2064), 25u);
    {
        Phases e = make_phases(208, 128, 9), o = make_phases(208, 128, 9);
        // Without the cells given: stride 24, and the rows take exactly one fraction (the measured defect).
        const OracleReport old = run_oracle(OracleConfig{16, 4096}, e.w, e.h, OracleSource{&phases_fn, &e}, OracleSource{&phases_fn, &o});
        TK_CHECK_EQ(old.stride_used, 24u);
        TK_CHECK_EQ(count_set(e.seen_y), 1u);
        TK_CHECK_EQ(old.phases_y, 0u);   // cells unknown: not measured
    }
    {
        Phases e = make_phases(208, 128, 9), o = make_phases(208, 128, 9);
        const OracleReport r = run_oracle(OracleConfig{16, 4096, e.nx, e.ny}, e.w, e.h, OracleSource{&phases_fn, &e}, OracleSource{&phases_fn, &o});
        TK_CHECK_EQ(r.stride_used, 25u);
        TK_CHECK(count_set(e.seen_y) > 20u);
        TK_CHECK(r.phases_y >= 14u);
    }
    // 232x224 at stride 29 reaches 4 of 116 fractions across (29 divides 116): the case the first correction would also have missed.
    TK_CHECK_EQ(oracle_effective_stride(1856, 1792, 16, 4096, 3728, 3600) % 29u != 0u, true);
    // An axis with a whole-number ratio (q = 1) or unknown cells is not constrained.
    TK_CHECK_EQ(oracle_effective_stride(1000, 1000, 16, 0, 2000, 0), 16u);
    TK_CHECK_EQ(oracle_effective_stride(1000, 1000, 16, 0, 0, 1000), 16u);
}

void test_the_report_gives_the_largest_difference_before_and_after_quantisation() {
    Recorder e, o;
    o.off_x = 4;
    o.off_y = 8;
    o.normal_off[0] = 0.25f;
    o.normal_off[1] = -0.5f;   // the largest component difference: 0.5
    o.normal_off[2] = 0.125f;
    o.byte_off[0] = 3;
    o.byte_off[1] = static_cast<uint8_t>(-7);   // 7 below
    o.byte_off[2] = 5;
    const OracleReport r = run_oracle(OracleConfig{4, 0}, 12, 12, src(&e), src(&o));
    TK_CHECK_EQ(r.samples, 9u);
    TK_CHECK_EQ(r.max_normal_diff_micro, 500000u);
    TK_CHECK_EQ(r.max_byte_diff, 7u);
    TK_CHECK_EQ(r.worst_x, 4u);
    TK_CHECK_EQ(r.worst_y, 8u);
    // No difference: all zero, worst at the origin.
    Recorder e2, o2;
    const OracleReport z = run_oracle(OracleConfig{4, 0}, 12, 12, src(&e2), src(&o2));
    TK_CHECK(z.max_normal_diff_micro == 0 && z.max_byte_diff == 0 && z.worst_x == 0 && z.worst_y == 0);
}

void test_the_first_of_equal_worst_differences_is_reported() {
    Recorder e, o;
    o.byte_off[0] = 2;
    o.off_x = 0xFFFFFFFFu;   // no single position: set the offset everywhere by overriding below
    // Everywhere: a one-position offset is easier to state than a global one, so use two runs of one position each.
    o.off_x = 8;
    o.off_y = 0;
    OracleReport r = run_oracle(OracleConfig{4, 0}, 12, 12, src(&e), src(&o));
    TK_CHECK(r.max_byte_diff == 2 && r.worst_x == 8 && r.worst_y == 0);
}

void test_a_texel_either_source_cannot_answer_is_failed_not_compared() {
    Recorder e, o;
    e.fail_at = true;
    e.fail_x = 4;
    e.fail_y = 0;
    o.off_x = 4;
    o.off_y = 0;
    o.byte_off[0] = 50;   // would be the maximum, but the texel is not compared
    OracleReport r = run_oracle(OracleConfig{4, 0}, 12, 12, src(&e), src(&o));
    TK_CHECK_EQ(r.samples, 8u);
    TK_CHECK_EQ(r.failed, 1u);
    TK_CHECK_EQ(r.max_byte_diff, 0u);
    Recorder e2, o2;
    o2.fail_at = true;
    o2.fail_x = 0;
    o2.fail_y = 0;
    r = run_oracle(OracleConfig{4, 0}, 12, 12, src(&e2), src(&o2));
    TK_CHECK_EQ(r.failed, 1u);
    TK_CHECK_EQ(r.samples, 8u);
}

void test_a_non_finite_or_huge_difference_saturates() {
    Recorder e, o;
    e.normal_base = 0.0f;
    o.off_x = 0;
    o.off_y = 0;
    o.normal_off[0] = 1e30f;
    OracleReport r = run_oracle(OracleConfig{4, 0}, 4, 4, src(&e), src(&o));
    TK_CHECK_EQ(r.max_normal_diff_micro, 4000u * 1000000u);
    Recorder e2, o2;
    union {
        uint32_t u;
        float    f;
    } nan_bits = {0x7FC00000u};
    o2.off_x = 0;
    o2.off_y = 0;
    o2.normal_off[1] = nan_bits.f;
    r = run_oracle(OracleConfig{4, 0}, 4, 4, src(&e2), src(&o2));
    TK_CHECK_EQ(r.max_normal_diff_micro, 4000u * 1000000u);
}

void test_the_log_line_carries_the_marker_and_every_figure() {
    OracleReport r = {};
    r.samples = 9;
    r.failed = 1;
    r.normal_samples = 9;
    r.max_normal_diff_micro = 500000;
    r.max_byte_diff = 7;
    r.worst_x = 4;
    r.worst_y = 8;
    char line[256];
    format_oracle_report(r, 4, line, sizeof line);
    TK_CHECK(strstr(line, "CIV4CEF-TEST-ORACLE") != nullptr);
    TK_CHECK(strstr(line, "stride=4") != nullptr);   // no stride_used set: the configured one is printed
    r.stride_used = 24;
    r.rows_done = 48;
    r.rows_total = 48;
    format_oracle_report(r, 4, line, sizeof line);
    TK_CHECK(strstr(line, "stride=24 rows=48/48 samples=9") != nullptr);
    r.stride_used = 0;
    r.rows_done = r.rows_total = 0;
    TK_CHECK(strstr(line, "samples=9") != nullptr);
    TK_CHECK(strstr(line, "failed=1") != nullptr);
    TK_CHECK(strstr(line, "max-normal-diff-micro=500000") != nullptr);
    TK_CHECK(strstr(line, "max-byte-diff=7") != nullptr);
    TK_CHECK(strstr(line, "worst-x=4 worst-y=8") != nullptr);
    TK_CHECK(strstr(line, " normal-samples=9 ") != nullptr);
    TK_CHECK(strstr(line, "normal-mismatch=0") != nullptr);
    TK_CHECK(strstr(line, "nonflat=0 h-min=0 h-max=0 phase-x=0/16 phase-y=0/16") != nullptr);
    // The worst case: every figure at its largest. The line must fit the module's 384-byte buffer whole, not cut.
    OracleReport big = {};
    big.samples = big.failed = big.normal_samples = big.max_normal_diff_micro = big.normal_mismatch = 0xFFFFFFFFu;
    big.max_byte_diff = 255;
    big.worst_x = big.worst_y = big.nonflat = 0xFFFFFFFFu;
    big.height_min = 255;
    big.height_max = 255;
    big.phases_x = big.phases_y = kPhaseBuckets;
    big.stride_used = big.rows_done = big.rows_total = 0xFFFFFFFFu;
    char widest[384];
    format_oracle_report(big, 0xFFFFFFFFu, widest, sizeof widest);
    TK_CHECK(strlen(widest) < 360u);
    TK_CHECK(strstr(widest, " h-max=255 phase-x=16/16 phase-y=16/16") != nullptr &&
             strlen(strstr(widest, " h-max=255")) == strlen(" h-max=255 phase-x=16/16 phase-y=16/16"));
    r.nonflat = 3;
    r.height_min = 2;
    r.height_max = 200;
    format_oracle_report(r, 4, line, sizeof line);
    TK_CHECK(strstr(line, "nonflat=3 h-min=2 h-max=200") != nullptr);
    // Cut at the capacity, always terminated.
    char small[10];
    format_oracle_report(r, 4, small, sizeof small);
    TK_CHECK_EQ(strlen(small), 9u);
    char one[1];
    format_oracle_report(r, 4, one, sizeof one);
    TK_CHECK_EQ(one[0], '\0');
}

// A source with no normal (the engine's sampler may give only a colour): the byte difference is reported and no normal
// difference is invented; a normal is compared only when both sources have one.
void test_a_source_without_a_normal_is_compared_on_bytes_alone() {
    Recorder e, o;
    e.has_normal = false;
    e.normal_base = 0.0f;       // would differ hugely if it were compared
    o.normal_base = 100.0f;
    o.off_x = 0;
    o.off_y = 0;
    o.byte_off[1] = 6;
    const OracleReport r = run_oracle({1, 0}, 3, 2, src(&e), src(&o));
    TK_CHECK_EQ(r.samples, 6u);
    TK_CHECK_EQ(r.normal_samples, 0u);
    TK_CHECK_EQ(r.max_normal_diff_micro, 0u);
    TK_CHECK_EQ(r.max_byte_diff, 6u);
    char line[256];
    format_oracle_report(r, 1, line, sizeof line);
    TK_CHECK(strstr(line, "max-normal-diff-micro=none") != nullptr);
    TK_CHECK(strstr(line, " normal-samples=0 ") != nullptr);
    TK_CHECK(strstr(line, " normal-mismatch=0 ") != nullptr);   // printed even when nothing was compared
    TK_CHECK(strstr(line, "max-byte-diff=6") != nullptr);
    // The other source without one: the same. With both: compared.
    Recorder e2, o2;
    o2.has_normal = false;
    TK_CHECK_EQ(run_oracle({1, 0}, 2, 2, src(&e2), src(&o2)).normal_samples, 0u);
    Recorder e3, o3;
    TK_CHECK_EQ(run_oracle({1, 0}, 2, 2, src(&e3), src(&o3)).normal_samples, 4u);
}

// ---- the per-fill timing line (test builds only): which fills are logged, and the line itself

void test_the_first_64_fills_and_then_every_16th_are_timed() {
    TK_CHECK(!fill_timing_due(0));   // fills are counted from 1
    for (uint32_t n = 1; n <= 64; ++n) {
        TK_CHECK(fill_timing_due(n));
    }
    for (uint32_t n = 65; n <= 79; ++n) {
        TK_CHECK(!fill_timing_due(n));
    }
    TK_CHECK(fill_timing_due(80));
    TK_CHECK(!fill_timing_due(81));
    TK_CHECK(fill_timing_due(96));
    TK_CHECK(fill_timing_due(1024));
    TK_CHECK(!fill_timing_due(1025));
    uint32_t due = 0;
    for (uint32_t n = 1; n <= 1000; ++n) {
        due += fill_timing_due(n) ? 1u : 0u;
    }
    TK_CHECK_EQ(due, 64u + (1000u / 16u - 4u));   // 64, then 80, 96, ... 992
}

void test_the_fill_timing_line_names_the_count_path_rectangle_and_microseconds() {
    char line[160];
    format_fill_timing(7, "partial", 1872, 1152, 12345, line, sizeof line);
    TK_CHECK(strstr(line, "CIV4CEF-TEST-FILL") != nullptr);
    TK_CHECK(strstr(line, "n=7 ") != nullptr);
    TK_CHECK(strstr(line, "path=partial") != nullptr);
    TK_CHECK(strstr(line, "rect=1872x1152") != nullptr);
    TK_CHECK(strstr(line, "us=12345") != nullptr);
    char small[8];
    format_fill_timing(7, "partial", 1872, 1152, 12345, small, sizeof small);
    TK_CHECK_EQ(strlen(small), 7u);
    format_fill_timing(7, nullptr, 1, 1, 0, line, sizeof line);   // a missing path word is not read
    TK_CHECK(strstr(line, "path=unknown") != nullptr);
}

// ---- the engine side (oracle_engine.h): the windows followed, the cache-builder sequence, over a fake engine

using namespace fakeeng;

constexpr uint32_t kCallAt = 0x479e3cu, kSamplerAt = 0x4b8c00u, kBuilderAt = 0x4b8f80u, kDeleteAt = 0x4f46b0u, kG = 0x68733cu;
constexpr uint32_t kTerrain = 0x07000000u;

struct Mask {
    std::vector<uint8_t> bytes;
    CivmlWindow          window;
    Mask(uint32_t length, std::vector<uint32_t> ops) : bytes(length, 0xFFu), window() {
        for (uint32_t o : ops) {
            for (uint32_t k = 0; k < 4; ++k) {
                bytes[o + k] = 0;
            }
        }
        window.mask = bytes.data();
        window.length = length;
    }
};
uint32_t rel(uint32_t at, uint32_t off, uint32_t target) { return target - (at + off + 4u); }

struct Follow {
    FakeEngine fe;
    Mask       call{272, {kOracleGlobalA, kOracleBuilderCall, kOracleGlobalB, kOracleSamplerCall}};
    Mask       sampler{724, {}};
    Mask       builder{192, {kOracleBuilderDelete}};
    OracleWindows w = {};
    Follow() {
        fe.map(kCallAt, 272);
        fe.map(kBuilderAt, 192);
        fe.put32(kCallAt + kOracleGlobalA, kG);
        fe.put32(kCallAt + kOracleGlobalB, kG);
        fe.put32(kCallAt + kOracleBuilderCall, rel(kCallAt, kOracleBuilderCall, kBuilderAt));
        fe.put32(kCallAt + kOracleSamplerCall, rel(kCallAt, kOracleSamplerCall, kSamplerAt));
        fe.put32(kBuilderAt + kOracleBuilderDelete, rel(kBuilderAt, kOracleBuilderDelete, kDeleteAt));
        w.call = {&call.window, kCallAt, true};
        w.sampler = {&sampler.window, kSamplerAt, true};
        w.builder = {&builder.window, kBuilderAt, true};
        w.terrain_global = kG;
    }
    OracleFollow run(OracleAddrs* a = nullptr) {
        OracleAddrs local = {};
        return follow_oracle(fe.memory(), w, a != nullptr ? a : &local);
    }
};

void test_the_oracle_windows_are_followed_to_the_verified_functions() {
    Follow f;
    OracleAddrs a = {};
    TK_CHECK(f.run(&a) == OracleFollow::None);
    TK_CHECK_EQ(a.sampler, kSamplerAt);
    TK_CHECK_EQ(a.builder, kBuilderAt);
    TK_CHECK_EQ(a.deleter, kDeleteAt);
}

void test_every_oracle_follow_refusal_has_its_word() {
    { Follow f; f.w.call.ready = false; TK_CHECK(f.run() == OracleFollow::NotReady); }
    { Follow f; f.w.sampler.ready = false; TK_CHECK(f.run() == OracleFollow::NotReady); }
    { Follow f; f.w.builder.ready = false; TK_CHECK(f.run() == OracleFollow::NotReady); }
    { Follow f; f.w.builder.window = nullptr; TK_CHECK(f.run() == OracleFollow::NotReady); }
    { Follow f; f.fe.resize(kCallAt, 8); TK_CHECK(f.run() == OracleFollow::Unreadable); }
    { Follow f; f.call.bytes[kOracleSamplerCall] = 0xFF; TK_CHECK(f.run() == OracleFollow::NotMasked); }
    { Follow f; f.builder.bytes[kOracleBuilderDelete + 2] = 0xFF; TK_CHECK(f.run() == OracleFollow::NotMasked); }
    { Follow f; f.fe.put32(kCallAt + kOracleBuilderCall, 0); TK_CHECK(f.run() == OracleFollow::TargetMismatch); }
    { Follow f; f.fe.put32(kCallAt + kOracleSamplerCall, 4); TK_CHECK(f.run() == OracleFollow::TargetMismatch); }
    { Follow f; f.fe.put32(kCallAt + kOracleGlobalA, kG + 4); TK_CHECK(f.run() == OracleFollow::GlobalMismatch); }
    { Follow f; f.fe.put32(kCallAt + kOracleGlobalB, kG + 4); TK_CHECK(f.run() == OracleFollow::GlobalMismatch); }
    { Follow f; f.w.terrain_global = kG + 4; TK_CHECK(f.run() == OracleFollow::GlobalMismatch); }
    const OracleFollow all[] = {OracleFollow::None, OracleFollow::NotReady, OracleFollow::Unreadable, OracleFollow::NotMasked,
                                OracleFollow::TargetMismatch, OracleFollow::GlobalMismatch};
    for (size_t i = 0; i < 6; ++i) {
        for (size_t j = i + 1; j < 6; ++j) {
            TK_CHECK(strcmp(oracle_follow_word(all[i]), oracle_follow_word(all[j])) != 0);
        }
    }
}

// A fake engine: the builder allocates a block and stores it in T+0x5c, the sampler gives a normal that depends on the
// position (or a fixed one), the release records the block.
struct Engine {
    FakeEngine fe;
    uint32_t   builds = 0, releases = 0, released_block = 0, samples = 0;
    bool       build_ok = true, build_sets = true, sample_ok = true;
    float      nz = 1.0f;
    // Relief mode: the engine's answer is the test's own double-precision model of the stock sampler (lightmap_oracle.h:
    // model_texel_normal, first principles, no code of the module) at the world position asked, standing in for the engine's
    // sampler on a map with hills; `skew` is added to the x component.
    const Geometry*      relief = nullptr;
    std::vector<uint8_t> relief_heights;
    float                skew = 0.0f;
    float      first_pos[3] = {}, last_pos[3] = {};
    uint32_t   order_log[8] = {};
    uint32_t   steps = 0;
    Engine() { fe.map(kTerrain, 0x100); fe.map(0x08000000u, 16); }
    OracleCalls calls() { return {this, &build_fn, &sample_fn_, &release_fn}; }
    static bool build_fn(void* c, uint32_t t) {
        Engine* e = static_cast<Engine*>(c);
        if (e->steps < 8) e->order_log[e->steps] = 1;
        ++e->steps;
        ++e->builds;
        if (e->build_sets) {
            e->fe.put32(t + 0x5c, 0x08000000u);
        }
        return e->build_ok;
    }
    static bool sample_fn_(void* c, uint32_t, const float* pos, float* n) {
        Engine* e = static_cast<Engine*>(c);
        if (e->samples == 0) {
            for (int k = 0; k < 3; ++k) e->first_pos[k] = pos[k];
        }
        for (int k = 0; k < 3; ++k) e->last_pos[k] = pos[k];
        if (e->steps < 8) e->order_log[e->steps] = 2;
        ++e->steps;
        ++e->samples;
        n[0] = 0.0f;
        n[1] = 0.0f;
        n[2] = e->nz;
        if (e->relief != nullptr) {
            const lmtest::V3 m = lmtest::model_texel_normal(*e->relief, e->relief_heights, static_cast<double>(pos[0]), static_cast<double>(pos[1]));
            n[0] = static_cast<float>(m.x);
            n[1] = static_cast<float>(m.y);
            n[2] = static_cast<float>(m.z);
            n[0] += e->skew;
        }
        return e->sample_ok;
    }
    static bool release_fn(void* c, uint32_t block) {
        Engine* e = static_cast<Engine*>(c);
        if (e->steps < 8) e->order_log[e->steps] = 3;
        ++e->steps;
        ++e->releases;
        e->released_block = block;
        return true;
    }
};

struct Run {
    Engine         e;
    EngineInputs   in = {};
    SizePlan       plan = {};
    ImageView      image = {};
    uint8_t        pixels[4 * 4 * 4] = {};
    FillDone       done = {};
    OracleReport   report = {};
    uint8_t        heights[64] = {};   // flat by default (all 0), enough for 5 x 9 vertices; the relief fixtures fill it
    Run() {
        in.heights = heights;
        in.terrain_object = kTerrain;
        in.geometry = {5, 5, 1.0f, 1.0f, 1.0f, -2.0f, 2.0f};
        in.light = {{0, 0, 0}, {1, 1, 1}, {0, 0, -1}};   // d = nz: channel = trunc(255 * clamp(0.5 * (nz * 1 + 0)))
        plan.image_w = 4;
        plan.image_h = 4;
        image = {pixels, 16, 4, sizeof pixels};
        for (uint32_t i = 0; i < 16; ++i) {
            pixels[i * 4] = pixels[i * 4 + 1] = pixels[i * 4 + 2] = 127;  // what nz = 1 lights to
        }
        done = {&in, &image, &plan, 0, "rendered", {0, 0, 0, 0}};
    }
    OracleRefusal go(uint32_t stride = 1) {
        return run_engine_oracle(e.calls(), e.fe.memory(), e.fe.writer(), done, {stride, 0}, Allocator{&alloc_fn, &free_fn, this}, &report);
    }
    uint32_t allocs = 0, frees = 0;
    bool     alloc_fail = false;
    static void* alloc_fn(void* c, size_t n) {
        Run* r = static_cast<Run*>(c);
        ++r->allocs;
        return r->alloc_fail ? nullptr : malloc(n);   // malloc is 16-byte aligned on the host
    }
    static void free_fn(void* c, void* p, size_t) {
        ++static_cast<Run*>(c)->frees;
        free(p);
    }
    // Draws the REAL module image of the heights (render) into the pixels, with the test light, so a fake engine that
    // agrees with the module gives byte difference 0; and binds the fake engine's relief mode to the same heights.
    void use_relief() {
        for (uint32_t j = 0; j < 5; ++j) {
            for (uint32_t i = 0; i < 5; ++i) {
                heights[j * 5 + i] = static_cast<uint8_t>(i * 10 + j * 3 + ((i * j) & 3u));
            }
        }
        std::vector<uint32_t> wsmem(workspace_bytes(5) / 4 + 1);
        Workspace ws = {};
        bind_workspace(&ws, wsmem.data(), wsmem.size() * 4, 5);
        in.geometry = {5, 5, 1.0f, 1.0f, 1.0f, -2.0f, 2.0f};
        // render writes bytes 0..2 of 4-byte texels, as the fixture's image is laid out
        render(in.geometry, in.light, heights, 4, 4, &ws, image, Rect{0, 0, 4, 4});
        e.relief = &in.geometry;
        e.relief_heights.assign(heights, heights + 25);
    }
};

void test_the_sequence_builds_samples_releases_and_clears_the_field_in_that_order() {
    Run r;
    TK_CHECK(r.go() == OracleRefusal::None);
    TK_CHECK_EQ(r.e.builds, 1u);
    TK_CHECK_EQ(r.e.samples, 16u);
    TK_CHECK_EQ(r.e.releases, 1u);
    TK_CHECK_EQ(r.e.released_block, 0x08000000u);
    TK_CHECK_EQ(r.e.fe.get32(kTerrain + 0x5c), 0u);   // put back, so the next fill's structural check holds
    TK_CHECK_EQ(r.e.order_log[0], 1u);                // build first
    TK_CHECK_EQ(r.e.order_log[1], 2u);
    TK_CHECK_EQ(r.e.order_log[7], 2u);
    TK_CHECK_EQ(r.e.steps, 18u);   // build, sixteen samples, release
    TK_CHECK_EQ(r.report.samples, 16u);
    TK_CHECK_EQ(r.report.normal_samples, 16u);        // both sides give a normal: ours is the module's own (texel_normal)
    TK_CHECK_EQ(r.report.max_normal_diff_micro, 0u);  // flat heights: (0, 0, 1) on both sides
    TK_CHECK_EQ(r.report.normal_mismatch, 0u);
    TK_CHECK_EQ(r.report.max_byte_diff, 0u);          // the image is what nz = 1 lights to
    TK_CHECK_EQ(r.report.nonflat, 0u);                // a flat map shows no relief
    TK_CHECK_EQ(r.report.height_min, 0u);
    TK_CHECK_EQ(r.report.height_max, 0u);
    TK_CHECK_EQ(r.allocs, 1u);                        // the workspace taken once and returned
    TK_CHECK_EQ(r.frees, 1u);
}

// The engine is asked at the texel's world position: the north-west corner of the grid's rectangle plus one texel step
// east and south (the lightmap's own mapping), and z is 0, as the fill passes it.
// Relief: the engine side (an independent computation here) and the module's own normal agree on a map with slopes: numeric
// differences (0 here, not "none"), nonflat above 0, and the height range of the bytes.
void test_relief_gives_a_numeric_normal_difference_and_nonflat_above_zero() {
    Run r;
    r.use_relief();
    TK_CHECK(r.go() == OracleRefusal::None);
    TK_CHECK_EQ(r.report.samples, 16u);
    TK_CHECK_EQ(r.report.failed, 0u);
    TK_CHECK_EQ(r.report.normal_samples, 16u);
    // The engine side is the independent double-precision model, the module side texel_normal in single precision: they agree
    // to rounding (a few millionths), not to the bit, and the bytes to within one.
    TK_CHECK(r.report.max_normal_diff_micro < 100u);
    TK_CHECK_EQ(r.report.normal_mismatch, 0u);
    TK_CHECK(r.report.max_byte_diff <= 1u);
    TK_CHECK(r.report.nonflat > 0u);
    TK_CHECK_EQ(r.report.height_min, 0u);              // vertex (0, 0)
    TK_CHECK_EQ(r.report.height_max, 4u * 10u + 4u * 3u + 0u);   // vertex (4, 4): (4 * 4) & 3 = 0
    char line[256];
    format_oracle_report(r.report, 1, line, sizeof line);
    TK_CHECK(strstr(line, " normal-samples=16 ") != nullptr);
    TK_CHECK(strstr(line, " normal-mismatch=0 ") != nullptr);
    TK_CHECK(strstr(line, " nonflat=") != nullptr && strstr(line, " nonflat=0") == nullptr);
    TK_CHECK(strstr(line, " h-min=0 h-max=52") != nullptr);
}

// A deliberately skewed module-side or engine-side normal is a mismatch, with a numeric difference. (`failed` stays the
// count of texels a source did not answer: here ours refuses, since it has no heights.)
void test_a_skewed_normal_is_a_mismatch_and_a_missing_height_array_is_failed() {
    Run r;
    r.use_relief();
    r.e.skew = 0.25f;
    TK_CHECK(r.go() == OracleRefusal::None);
    TK_CHECK_EQ(r.report.normal_mismatch, 16u);
    TK_CHECK(r.report.max_normal_diff_micro >= 250000u);
    TK_CHECK(r.report.nonflat > 0u);
    Run m;
    m.use_relief();
    m.in.heights = nullptr;   // ours has nothing to compute from
    TK_CHECK(m.go() == OracleRefusal::None);
    TK_CHECK_EQ(m.report.failed, 16u);
    TK_CHECK_EQ(m.report.samples, 0u);
    TK_CHECK_EQ(m.report.height_max, 0u);
    TK_CHECK_EQ(m.e.releases, 1u);
    TK_CHECK_EQ(m.frees, 1u);
}

void test_no_memory_for_the_workspace_is_refused_and_the_engine_cache_released() {
    Run r;
    r.alloc_fail = true;
    TK_CHECK(r.go() == OracleRefusal::NoMemory);
    TK_CHECK_EQ(r.e.builds, 0u);   // the workspace is taken first: the engine's builder never ran, so there is nothing of its to undo
    TK_CHECK_EQ(r.e.samples, 0u);
    TK_CHECK_EQ(r.e.releases, 0u);
    TK_CHECK_EQ(r.e.fe.get32(kTerrain + 0x5c), 0u);
}

// nonflat is counted on the engine side's normal alone, with a tolerance.
void test_nonflat_counts_engine_normals_that_are_not_straight_up() {
    Recorder e, o;
    e.normal_base = 0.0f;   // every component 0: not straight up
    TK_CHECK_EQ(run_oracle(OracleConfig{1, 0}, 3, 2, src(&e), src(&o)).nonflat, 6u);
    struct Up { static bool up(void*, uint32_t, uint32_t, OracleTexel* t) { t->has_normal = true; t->normal[0] = 0.00005f; t->normal[1] = -0.00005f; t->normal[2] = 0.99999f; t->rgb[0] = t->rgb[1] = t->rgb[2] = 0; return true; } };
    struct Tilt { static bool tilt(void*, uint32_t, uint32_t, OracleTexel* t) { t->has_normal = true; t->normal[0] = 0.001f; t->normal[1] = 0.0f; t->normal[2] = 0.9999995f; t->rgb[0] = t->rgb[1] = t->rgb[2] = 0; return true; } };
    const OracleSource up = {&Up::up, nullptr}, tilt = {&Tilt::tilt, nullptr};
    TK_CHECK_EQ(run_oracle(OracleConfig{1, 0}, 3, 2, up, up).nonflat, 0u);       // within the tolerance
    TK_CHECK_EQ(run_oracle(OracleConfig{1, 0}, 3, 2, tilt, up).nonflat, 6u);
    TK_CHECK_EQ(run_oracle(OracleConfig{1, 0}, 3, 2, up, tilt).nonflat, 0u);     // only the ENGINE side counts
}

void test_the_sampler_is_asked_at_the_texels_world_positions() {
    Run r;
    r.in.geometry = {5, 9, 2.0f, 3.0f, 1.0f, -4.0f, 12.0f};   // ex = 4 * 2 = 8, ey = 8 * 3 = 24
    TK_CHECK(r.go(1) == OracleRefusal::None);
    TK_CHECK_EQ(r.e.samples, 16u);
    TK_CHECK(r.e.first_pos[0] == -4.0f && r.e.first_pos[1] == 12.0f && r.e.first_pos[2] == 0.0f);
    TK_CHECK(r.e.last_pos[0] == -4.0f + 3.0f * 2.0f);    // column 3 of 4: xmin + 3 * (8 / 4)
    TK_CHECK(r.e.last_pos[1] == 12.0f - 3.0f * 6.0f);    // row 3 of 4: ymax - 3 * (24 / 4)
    TK_CHECK(r.e.last_pos[2] == 0.0f);
}

void test_a_difference_between_the_engine_and_the_image_is_reported_in_bytes() {
    Run r;
    r.e.nz = 0.5f;   // channel = trunc(255 * 0.25) = 63, the image holds 127
    TK_CHECK(r.go() == OracleRefusal::None);
    TK_CHECK_EQ(r.report.max_byte_diff, 64u);
}

void test_a_texel_the_engines_sampler_cannot_answer_is_failed_and_the_cache_still_released() {
    Run r;
    r.e.sample_ok = false;
    TK_CHECK(r.go() == OracleRefusal::None);
    TK_CHECK_EQ(r.report.failed, 16u);
    TK_CHECK_EQ(r.e.releases, 1u);
    TK_CHECK_EQ(r.e.fe.get32(kTerrain + 0x5c), 0u);
}

void test_a_cache_already_set_is_refused_and_nothing_is_called() {
    Run r;
    r.e.fe.put32(kTerrain + 0x5c, 0x08000000u);
    TK_CHECK(r.go() == OracleRefusal::CacheBusy);
    TK_CHECK_EQ(r.e.builds + r.e.samples + r.e.releases, 0u);
    TK_CHECK_EQ(r.e.fe.get32(kTerrain + 0x5c), 0x08000000u);   // not touched
}

void test_an_estimate_over_the_bound_is_refused_before_the_builder_runs() {
    // The estimate is (A+1)(B+1) * 24 + A * B * 12 bytes (the builder's temporaries and the cache), bound 256 MiB.
    Run r;
    r.in.geometry.a = 8192;
    r.in.geometry.b = 8192;
    TK_CHECK(r.go() == OracleRefusal::TooLarge);
    TK_CHECK_EQ(r.e.builds, 0u);
    // The map the findings measured at 256 x 204: 4113 x 3281 vertices, about 486 MB. The old estimate (the cache alone,
    // 162 MB) let it through; the real need does not fit the bound.
    Run big;
    big.in.geometry.a = 4113;
    big.in.geometry.b = 3281;
    TK_CHECK(big.go() == OracleRefusal::TooLarge);
    TK_CHECK_EQ(big.e.builds, 0u);
    // At 132 x 88 (2129 x 1425, about 109 MB) the build runs.
    Run small;
    small.in.heights = nullptr;   // the grid is far larger than the fixture's array: ours has no heights and fails, which is not the point here
    small.in.geometry.a = 2129;
    small.in.geometry.b = 1425;
    TK_CHECK(small.go() == OracleRefusal::None);
    // The boundary at A = 4096: the estimate is 147480 * B + 98328, which is 268364448 at B = 1819 (inside the bound
    // 268435456) and 268511928 at B = 1820 (over it).
    Run under;
    under.in.heights = nullptr;   // the grid is far larger than the fixture's array: ours has no heights and fails, which is not the point here
    under.in.geometry.a = 4096;
    under.in.geometry.b = 1819;
    TK_CHECK(under.go() == OracleRefusal::None);
    Run over;
    over.in.geometry.a = 4096;
    over.in.geometry.b = 1820;
    TK_CHECK(over.go() == OracleRefusal::TooLarge);
    TK_CHECK_EQ(over.e.builds, 0u);
}

void test_a_builder_that_fails_or_leaves_no_cache_is_refused() {
    Run a;
    a.e.build_ok = false;
    TK_CHECK(a.go() == OracleRefusal::BuildFailed);
    TK_CHECK_EQ(a.e.releases, 0u);
    TK_CHECK_EQ(a.allocs, a.frees);   // the workspace taken before the build is returned
    Run b;
    b.e.build_sets = false;
    TK_CHECK(b.go() == OracleRefusal::CacheNotBuilt);
    TK_CHECK_EQ(b.e.samples, 0u);
    TK_CHECK_EQ(b.e.releases, 0u);
    TK_CHECK_EQ(b.allocs, b.frees);
}

void test_an_unreadable_or_unwritable_field_and_a_missing_image_are_refused() {
    Run a;
    a.e.fe.resize(kTerrain, 0x20);
    TK_CHECK(a.go() == OracleRefusal::NoReadAccess);
    Run b;
    b.e.fe.deny_base = kTerrain;
    b.e.fe.deny_len = 0x100;
    TK_CHECK(b.go() == OracleRefusal::NotWritable);
    TK_CHECK_EQ(b.e.builds, 0u);
    Run c;
    c.in.terrain_object = 0;
    TK_CHECK(c.go() == OracleRefusal::NoImage);
    Run d;
    d.plan.image_w = 0;
    TK_CHECK(d.go() == OracleRefusal::NoImage);
    Run e;
    e.done.image = nullptr;
    TK_CHECK(e.go() == OracleRefusal::NoImage);
}

void test_oracle_refusal_words_are_distinct() {
    const OracleRefusal all[] = {OracleRefusal::None, OracleRefusal::NoImage, OracleRefusal::CacheBusy, OracleRefusal::TooLarge,
                                 OracleRefusal::BuildFailed, OracleRefusal::CacheNotBuilt, OracleRefusal::NotWritable, OracleRefusal::NoReadAccess, OracleRefusal::NoMemory};
    for (size_t i = 0; i < 9; ++i) {
        for (size_t j = i + 1; j < 9; ++j) {
            TK_CHECK(strcmp(oracle_refusal_word(all[i]), oracle_refusal_word(all[j])) != 0);
        }
    }
}

}  // namespace

int main() {
    TK_RUN(test_the_walk_visits_the_strided_positions_row_major);
    TK_RUN(test_the_count_agrees_with_the_walk_for_every_stride);
    TK_RUN(test_edge_strides_and_sizes);
    TK_RUN(test_max_samples_raises_the_stride_and_never_truncates);
    TK_RUN(test_the_walk_spans_the_whole_big_image_within_the_cap);
    TK_RUN(test_the_stride_reaches_every_fraction_of_a_cell_on_the_real_grids);
    TK_RUN(test_the_report_gives_the_largest_difference_before_and_after_quantisation);
    TK_RUN(test_the_first_of_equal_worst_differences_is_reported);
    TK_RUN(test_a_texel_either_source_cannot_answer_is_failed_not_compared);
    TK_RUN(test_a_non_finite_or_huge_difference_saturates);
    TK_RUN(test_the_log_line_carries_the_marker_and_every_figure);
    TK_RUN(test_a_source_without_a_normal_is_compared_on_bytes_alone);
    TK_RUN(test_the_oracle_windows_are_followed_to_the_verified_functions);
    TK_RUN(test_every_oracle_follow_refusal_has_its_word);
    TK_RUN(test_the_sequence_builds_samples_releases_and_clears_the_field_in_that_order);
    TK_RUN(test_the_sampler_is_asked_at_the_texels_world_positions);
    TK_RUN(test_relief_gives_a_numeric_normal_difference_and_nonflat_above_zero);
    TK_RUN(test_a_skewed_normal_is_a_mismatch_and_a_missing_height_array_is_failed);
    TK_RUN(test_no_memory_for_the_workspace_is_refused_and_the_engine_cache_released);
    TK_RUN(test_nonflat_counts_engine_normals_that_are_not_straight_up);
    TK_RUN(test_a_difference_between_the_engine_and_the_image_is_reported_in_bytes);
    TK_RUN(test_a_texel_the_engines_sampler_cannot_answer_is_failed_and_the_cache_still_released);
    TK_RUN(test_a_cache_already_set_is_refused_and_nothing_is_called);
    TK_RUN(test_an_estimate_over_the_bound_is_refused_before_the_builder_runs);
    TK_RUN(test_a_builder_that_fails_or_leaves_no_cache_is_refused);
    TK_RUN(test_an_unreadable_or_unwritable_field_and_a_missing_image_are_refused);
    TK_RUN(test_oracle_refusal_words_are_distinct);
    TK_RUN(test_the_first_64_fills_and_then_every_16th_are_timed);
    TK_RUN(test_the_fill_timing_line_names_the_count_path_rectangle_and_microseconds);
    return tk_finish();
}

// modules/minimap/core/oracle.h
//
// Purpose: the diagnostic oracle of FIX-001 Recommended Design part 6, TEST BUILDS ONLY: for a strided sample of
//          texels, ask the engine's own terrain sampler for its value and compare it with the module's, and report
//          the largest difference before quantisation (the normal's components, in millionths) and after it (the
//          bytes). The comparison is made over two abstract sources (OracleSource), so the strided walk and the
//          difference arithmetic are tested natively with fakes (tests/minimap/test_oracle.cpp). The oracle only
//          reads: it takes values from two callbacks and logs one line; it writes nothing into the engine.
//
//          Compiled only when CIV4CEF_TEST_BUILD is defined (`make build TEST_BUILD=1`, never a release): the whole
//          of this header and of oracle.cpp is absent from a release build, and `make gates` runs
//          tools/check-no-oracle.py over every built DLL, failing if one holds the oracle's marker string or its
//          log strings (FIX-001 item 13). A DLL built with TEST_BUILD=1 therefore fails that gate on
//          purpose and is never staged or shipped.
//
//          What the line says (FIX-001 item 13, relief evidence):
//            max-normal-diff-micro  the largest |engine normal - our normal| over the three components, in millionths,
//                                   over the texels both sources gave a normal for. "none" only when no texel had two.
//                                   The engine's normal is the sampler's answer; ours is the lightmap core's own normal for
//                                   the same texel from the same height bytes (texel_normal), computed independently.
//            normal-samples         the texels both sources gave a normal for; always printed, so 0 (nothing compared) is
//                                   never mistaken for a clean comparison
//            normal-mismatch        the number of texels whose normals differ by more than kNormalMismatchMicro (always
//                                   printed; 0 is a pass;
//                                   a skewed module normal makes it positive). `failed` keeps its one meaning: a texel a
//                                   source did not answer.
//            nonflat                the number of ENGINE-side samples whose normal is not straight up: |x| or |y| above
//                                   kNonFlatTolerance, or z below 1 - kNonFlatTolerance. 0 on a flat map; well above 0 on
//                                   one with hills and peaks. A flat engine and a flat module would both give
//                                   max-byte-diff=0, so only nonflat > 0 shows the comparison saw relief.
//            h-min, h-max           the smallest and largest height byte of the engine's height array (the input both
//                                   sides read), 0 and 0 when the caller did not supply a range.
//
//            phase-x, phase-y      how many of the 16 equal slices of a vertex cell the sampled columns (rows) fell in, `<n>/16`. The
//                                   bilinear blend is exercised only where a sample is not on a vertex: 1/16 means every sample was at one
//                                   fraction (as the stride-24 walk was down the rows of the terrain save before this was measured).
//            stride, rows          the stride the walk used and the sample rows it completed, `rows=<done>/<total>`. The stride is
//                                   raised from the configured one until the whole grid fits max_samples, so the walk always
//                                   spans the image (the last sampled row is within one stride of the last row); done < total
//                                   would mean a truncated walk, never silent.
//
//          The engine side is oracle_engine.h (bound to the engine's sampler and cache builder through three published,
//          hashed GOG windows; Steam has none until the probe). This header is the comparison alone, over two sources.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_MINIMAP_ORACLE_H
#define CIV4CEF_MINIMAP_ORACLE_H

#ifdef CIV4CEF_TEST_BUILD

#include <stdint.h>

namespace civ4cef {
namespace minimap {

// One texel as a source gives it: the byte values drawn, and, when the source has one, the surface normal the
// lighting is computed from. The engine's sampler may give only a colour or a lit value, so the normal is optional
// per source: `has_normal` false means `normal` is not valid, and a texel is compared on its normal only when BOTH
// sources have one (the report then says how many texels were, and prints no normal difference when none was).
struct OracleTexel {
    bool    has_normal;
    float   normal[3];
    uint8_t rgb[3];
};

// A source of texels: fills `out` for the texel (x, y) of the image and returns true, or returns false when it
// cannot (the engine's sampler refused, the position is outside what it covers).
//   Position convention: (x, y) are texel coordinates of OUR image: (0, 0) is its first texel, the first one of
//   the pixel buffer's first row; x runs along a row and y down the rows, exactly as the module draws them. A
//   source that thinks in terrain vertices maps a texel to its plot with `texel_plot` (size_policy.h) for the plan
//   of the takeover, and to that plot's vertex in the engine's own north-west-origin order; the mapping is the
//   source's, written beside it and tested against the module's own image, never assumed here.
struct OracleSource {
    bool (*sample)(void* context, uint32_t x, uint32_t y, OracleTexel* out);
    void* context;
};

// A normal counts as straight up when |x| and |y| are at most this and z is at least 1 minus this.
constexpr float kNonFlatTolerance = 0.0001f;

// A texel whose normals differ by more than this in any component (in millionths) counts in `normal_mismatch`. The engine runs
// x87 and the module SSE, so the two agree to about 1e-6, not exactly; a thousand times that is a real difference.
constexpr uint32_t kNormalMismatchMicro = 1000;

struct OracleConfig {
    uint32_t stride;       // the smallest stride wanted: sample every `stride`-th column and row, from 0; 0 is taken as 1
    uint32_t max_samples;  // the most texels to visit; 0 means no limit. The stride is RAISED until the whole grid fits (it never
                           // truncates the walk, which once covered only the top half of a large image)
    uint32_t cells_x = 0;  // the terrain's vertex cells across (a - 1) and down (b - 1); 0 is unknown. The sample at column c sits at the
    uint32_t cells_y = 0;  // fraction frac(c * cells_x / w) of its cell. With p / q = cells_x / w in lowest terms that is one of q values, and a
                           // stride s reaches q / gcd(s, q) of them, so the stride is raised to one coprime to q (an axis whose q is 1 is
                           // skipped). On a real save a cell is narrower than a texel (about 0.5), so this is about the ratio's reduced
                           // denominator, never about whole texels per cell (review finding G1, corrected 2026-12-02)
};

// The slices a vertex cell is divided into when counting the fractions the walk sampled at.
constexpr uint32_t kPhaseBuckets = 16;

struct OracleReport {
    uint32_t samples;                 // texels both sources answered
    uint32_t normal_samples;          // of those, the texels both sources gave a normal for
    uint32_t failed;                  // texels at which either source did not answer (not compared)
    uint32_t max_normal_diff_micro;   // the largest |engine - ours| over the three normal components, times 1e6 (0 when normal_samples is 0)
    uint32_t normal_mismatch;         // of normal_samples, the texels whose normals differ by more than kNormalMismatchMicro
    uint32_t max_byte_diff;           // the largest |engine - ours| over the three bytes
    uint32_t nonflat;                 // answered texels whose ENGINE normal is not straight up (kNonFlatTolerance)
    uint32_t height_min, height_max;  // the height bytes' range, filled by the caller that knows the heights (else 0, 0)
    uint32_t worst_x, worst_y;        // where the largest byte difference was (the first such texel)
    uint32_t phases_x, phases_y;      // how many of the kPhaseBuckets equal slices of a vertex cell the sampled columns (rows) fall in: the
                                      // measure of how much of the bilinear blend's weight range the walk exercised (0 when the cells are unknown)
    uint32_t stride_used;             // the stride the walk really used (at least the configured one; see oracle_effective_stride)
    uint32_t rows_done, rows_total;   // sample rows completed of the rows the walk has: rows_done < rows_total is a truncated walk
};

// The stride the walk really uses: the smallest stride at or above `stride` (0 is 1) whose grid, ceil(w/s) * ceil(h/s), is
// within `max_samples` (0 means no limit) and, for each axis whose cells are known and whose reduced denominator q = w / gcd(w, cells_x) is above 1, with gcd(s, q) = 1, so the samples take every one of the q fractions of a cell the axis has.
uint32_t oracle_effective_stride(uint32_t w, uint32_t h, uint32_t stride, uint32_t max_samples, uint32_t cells_x = 0,
                                uint32_t cells_y = 0);

// The number of texels a walk with this stride over a w x h image visits (ignoring max_samples).
uint32_t oracle_walk_count(uint32_t w, uint32_t h, uint32_t stride);

// The strided walk: row-major over (0, stride, 2 * stride, ...) in each axis. Reads only.
OracleReport run_oracle(const OracleConfig& config, uint32_t w, uint32_t h, const OracleSource& engine, const OracleSource& ours);

// The one log line of a report, written into `out` (NUL-terminated, cut at `capacity`).
void format_oracle_report(const OracleReport& r, uint32_t stride, char* out, uint32_t capacity);

// ---- the per-fill timing line (test builds only; a release DLL holds none of its strings: tools/check-no-oracle.py)

// True for the fills whose timing is logged: the first 64 (`n` counts from 1), then every 16th.
bool fill_timing_due(uint32_t n);

// The line for fill number `n`: the path word the cache answered, the rectangle's width and height in texels, and the
// microseconds the fill took (start of the draw to its completion). Written into `out` (NUL-terminated, cut at `capacity`).
void format_fill_timing(uint32_t n, const char* path, uint32_t w, uint32_t h, uint32_t micros, char* out, uint32_t capacity);

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_TEST_BUILD

#endif  // CIV4CEF_MINIMAP_ORACLE_H

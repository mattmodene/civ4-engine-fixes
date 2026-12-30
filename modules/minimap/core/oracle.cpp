// modules/minimap/core/oracle.cpp
//
// Purpose: the test-build-only oracle (oracle.h). The whole file is empty unless CIV4CEF_TEST_BUILD is defined.
//          The log line starts with kOracleMarker, a string no release DLL may hold (tools/check-no-oracle.py).
// Authors: Matt Modene (@mattmodene)

#ifdef CIV4CEF_TEST_BUILD

#include "modules/minimap/core/oracle.h"

#include "vendor/loader/lib/fixkit/text.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace minimap {

namespace {

// The marker the release gate looks for, beside the line's own words.
constexpr const char* kOracleMarker = "CIV4CEF-TEST-ORACLE";

uint32_t abs_diff_u8(uint8_t a, uint8_t b) {
    return a > b ? static_cast<uint32_t>(a - b) : static_cast<uint32_t>(b - a);
}

// |a - b| in millionths, rounded down, saturating; a non-finite input saturates (a difference nobody can read).
uint32_t diff_micro(float a, float b) {
    float d = a - b;
    if (d < 0.0f) {
        d = -d;
    }
    if (!(d == d) || d > 4000.0f) {
        return 4000u * 1000000u;
    }
    return static_cast<uint32_t>(d * 1000000.0f);
}

}  // namespace

uint32_t oracle_walk_count(uint32_t w, uint32_t h, uint32_t stride) {
    if (stride == 0) {
        stride = 1;
    }
    // 64-bit: w + stride - 1 wraps for a stride near 2^32 (the count of a walk is the ceiling of w / stride).
    const uint64_t nx = (static_cast<uint64_t>(w) + stride - 1u) / stride;
    const uint64_t ny = (static_cast<uint64_t>(h) + stride - 1u) / stride;
    const uint64_t n = nx * ny;
    return n > 0xFFFFFFFFu ? 0xFFFFFFFFu : static_cast<uint32_t>(n);   // saturates (w = h = 65536 at stride 1)
}

namespace {
uint32_t gcd_u32(uint32_t a, uint32_t b) {
    while (b != 0) {
        const uint32_t t = a % b;
        a = b;
        b = t;
    }
    return a;
}


// The reduced denominator of cells / extent: how many different fractions of a cell the texels of an axis can take (1 when
// the cells are unknown or the ratio is a whole number).
uint32_t phase_denominator(uint32_t extent, uint32_t cells) {
    return (extent == 0 || cells == 0) ? 1u : extent / gcd_u32(extent, cells);
}

// How many of kPhaseBuckets slices of a cell the columns 0, stride, 2 * stride ... of an axis fall in. Integer arithmetic only:
// the fraction of column c is (c * cells mod extent) / extent.
uint32_t phase_buckets_hit(uint32_t extent, uint32_t cells, uint32_t stride) {
    if (extent == 0 || cells == 0 || stride == 0) {
        return 0;
    }
    uint32_t mask = 0;
    for (uint64_t c = 0; c < extent; c += stride) {
        const uint64_t rem = (c * cells) % extent;
        mask |= 1u << static_cast<uint32_t>(rem * kPhaseBuckets / extent);
    }
    uint32_t n = 0;
    for (; mask != 0; mask &= mask - 1u) {
        ++n;
    }
    return n;
}
}  // namespace

uint32_t oracle_effective_stride(uint32_t w, uint32_t h, uint32_t stride, uint32_t max_samples, uint32_t cells_x,
                                uint32_t cells_y) {
    const uint32_t qx = phase_denominator(w, cells_x), qy = phase_denominator(h, cells_y);
    uint32_t s = stride == 0 ? 1u : stride;
    const uint32_t big = w > h ? w : h;
    for (;; ++s) {
        bool fits = true;
        if (max_samples != 0 && s < big) {
            const uint64_t nx = (static_cast<uint64_t>(w) + s - 1u) / s;
            const uint64_t ny = (static_cast<uint64_t>(h) + s - 1u) / s;
            fits = nx * ny <= max_samples;
        }
        const bool coprime = (qx <= 1 || gcd_u32(s, qx) == 1u) && (qy <= 1 || gcd_u32(s, qy) == 1u);
        if (fits && coprime) {
            return s;
        }
    }
}

OracleReport run_oracle(const OracleConfig& config, uint32_t w, uint32_t h, const OracleSource& engine, const OracleSource& ours) {
    OracleReport r = {};
    if (engine.sample == nullptr || ours.sample == nullptr) {
        return r;
    }
    const uint32_t stride = oracle_effective_stride(w, h, config.stride, config.max_samples, config.cells_x, config.cells_y);
    r.stride_used = stride;
    r.phases_x = phase_buckets_hit(w, config.cells_x, stride);
    r.phases_y = phase_buckets_hit(h, config.cells_y, stride);
    r.rows_total = (w == 0 || h == 0) ? 0u : static_cast<uint32_t>((static_cast<uint64_t>(h) + stride - 1u) / stride);
    for (uint32_t y = 0; y < h; y += stride) {
        for (uint32_t x = 0; x < w; x += stride) {
            if (config.max_samples != 0 && r.samples + r.failed >= config.max_samples) {
                return r;
            }
            OracleTexel e = {};
            OracleTexel o = {};
            if (!engine.sample(engine.context, x, y, &e) || !ours.sample(ours.context, x, y, &o)) {
                ++r.failed;
                continue;
            }
            ++r.samples;
            if (e.has_normal) {
                const float ax = e.normal[0] < 0.0f ? -e.normal[0] : e.normal[0];
                const float ay = e.normal[1] < 0.0f ? -e.normal[1] : e.normal[1];
                if (!(ax <= kNonFlatTolerance && ay <= kNonFlatTolerance && e.normal[2] >= 1.0f - kNonFlatTolerance)) {
                    ++r.nonflat;
                }
            }
            const bool both_normals = e.has_normal && o.has_normal;
            if (both_normals) {
                ++r.normal_samples;
            }
            bool mismatch = false;
            for (unsigned k = 0; k < 3; ++k) {
                if (both_normals) {
                    const uint32_t dn = diff_micro(e.normal[k], o.normal[k]);
                    if (dn > r.max_normal_diff_micro) {
                        r.max_normal_diff_micro = dn;
                    }
                    mismatch = mismatch || dn > kNormalMismatchMicro;
                }
                const uint32_t db = abs_diff_u8(e.rgb[k], o.rgb[k]);
                if (db > r.max_byte_diff) {
                    r.max_byte_diff = db;
                    r.worst_x = x;
                    r.worst_y = y;
                }
            }
            if (mismatch) {
                ++r.normal_mismatch;
            }
        }
        ++r.rows_done;
    }
    return r;
}

void format_oracle_report(const OracleReport& r, uint32_t stride, char* out, uint32_t capacity) {
    if (out == nullptr || capacity == 0) {
        return;
    }
    Text<384> t;
    t.put(kOracleMarker);
    t.put_u32(" oracle: stride=", r.stride_used != 0 ? r.stride_used : (stride == 0 ? 1u : stride));
    t.put_u32(" rows=", r.rows_done);
    t.put_u32("/", r.rows_total);
    t.put_u32(" samples=", r.samples);
    t.put_u32(" failed=", r.failed);
    t.put_u32(" normal-samples=", r.normal_samples);   // always: 0 says no normal was compared, so a clean line cannot be misread
    if (r.normal_samples == 0) {
        t.put(" max-normal-diff-micro=none");  // no source gave a normal: there is no difference to report
    } else {
        t.put_u32(" max-normal-diff-micro=", r.max_normal_diff_micro);
    }
    t.put_u32(" normal-mismatch=", r.normal_mismatch);
    t.put_u32(" max-byte-diff=", r.max_byte_diff);
    t.put_u32(" worst-x=", r.worst_x);
    t.put_u32(" worst-y=", r.worst_y);
    t.put_u32(" nonflat=", r.nonflat);
    t.put_u32(" h-min=", r.height_min);
    t.put_u32(" h-max=", r.height_max);
    t.put_u32(" phase-x=", r.phases_x);
    t.put_u32("/", kPhaseBuckets);
    t.put_u32(" phase-y=", r.phases_y);
    t.put_u32("/", kPhaseBuckets);
    uint32_t i = 0;
    for (; i + 1 < capacity && t.buf[i] != '\0'; ++i) {
        out[i] = t.buf[i];
    }
    out[i] = '\0';
}

bool fill_timing_due(uint32_t n) {
    return n != 0 && (n <= 64u || n % 16u == 0u);
}

void format_fill_timing(uint32_t n, const char* path, uint32_t w, uint32_t h, uint32_t micros, char* out, uint32_t capacity) {
    if (out == nullptr || capacity == 0) {
        return;
    }
    Text<160> t;
    t.put("CIV4CEF-TEST-FILL");
    t.put_u32(" n=", n);
    t.put(" path=");
    t.put(path != nullptr ? path : "unknown");
    t.put_u32(" rect=", w);
    t.put_u32("x", h);
    t.put_u32(" us=", micros);
    uint32_t i = 0;
    for (; i + 1 < capacity && t.buf[i] != '\0'; ++i) {
        out[i] = t.buf[i];
    }
    out[i] = '\0';
}

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_TEST_BUILD

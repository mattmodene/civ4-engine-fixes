// lib/fixkit/fmath.h
//
// Purpose: the small single-precision steps the fix modules share, with no library call: a bit cast, a
//          finite test, a square root that is one instruction, a clamp to [0, 1] that sends NaN to 0, the
//          truncating quantisation of a unit value to a byte, and the normaliser of a 3-vector with a zero
//          case. The module DLLs have no C runtime and no libm, so each is a compiler builtin or a few
//          lines of arithmetic. Header-only; restricted subset (no allocation, no library call).
// Authors: Matt Modene (@mattmodene)
//
// The square root is `__builtin_sqrtf`. With the default `-fmath-errno` the compiler guards it with a call to
// the library `sqrtf` for a negative argument, and a CRT-free DLL has none: a module that includes this
// header builds with `-fno-math-errno` (modules/minimap/module.mk does). The host tests link libm and need
// no flag.
//
// Single precision, one operation at a time, no fused multiply-add: the target (i686, SSE2) has none, and
// the callers rely on the same operations giving the same bits on every run. A module and its native tests
// build with `-ffp-contract=off` (modules/minimap/module.mk), so a host whose compiler would fuse (clang's
// default on a target with an FMA) gives the same bits as the target.

#ifndef CIVML_FIXKIT_FMATH_H
#define CIVML_FIXKIT_FMATH_H

#include <stdint.h>

namespace civml {

inline float float_from_bits(uint32_t bits) {
    return __builtin_bit_cast(float, bits);
}

inline uint32_t float_to_bits(float f) {
    return __builtin_bit_cast(uint32_t, f);
}

// True for every value but an infinity and a NaN.
inline bool is_finite(float f) {
    return __builtin_isfinite(f);
}

inline float abs_f(float f) {
    return f < 0.0f ? -f : f;
}

inline float sqrt_f(float f) {
    return __builtin_sqrtf(f);
}

// `v` limited to [0, 1]. A NaN fails `v >= 0`, so it becomes 0 like a negative value; the conversion in
// unit_to_byte then never sees a NaN.
inline float clamp01(float v) {
    return !(v >= 0.0f) ? 0.0f : (v > 1.0f ? 1.0f : v);
}

// A unit value as a byte, truncating toward zero (never rounding): trunc(255 * c) for c in [0, 1].
inline uint8_t unit_to_byte(float c) {
    return static_cast<uint8_t>(static_cast<int>(255.0f * c));
}

// Scales `v` to unit length in place. A length at or below 1e-6 (or a NaN length) gives the zero vector, else
// each component is multiplied by the reciprocal of the length, in that order: the engine's own helper does
// it this way, and the order decides the last bit.
inline void normalise3(float* v) {
    const float len = sqrt_f(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
    if (!(len > 1e-6f)) {
        v[0] = 0.0f;
        v[1] = 0.0f;
        v[2] = 0.0f;
        return;
    }
    const float inv = 1.0f / len;
    v[0] *= inv;
    v[1] *= inv;
    v[2] *= inv;
}

}  // namespace civml

#endif  // CIVML_FIXKIT_FMATH_H

// lib/fixkit/bytes.h
//
// Purpose: bulk byte routines for the fix modules, in 32-bit words where they can. The CRT-free DLLs link the
//          loader's `minicrt`, whose `memcpy` and `memcmp` are plain byte loops ("speed is not the point of
//          that file"), and a module that copies a megabyte image or compares a 13 MB height array every
//          fill needs more. These move or compare four bytes at a time through `__builtin_memcpy` (a
//          fixed-size copy the compiler turns into one load or store, which is not a library call and so is
//          not rewritten under -ffreestanding), and finish the tail bytewise. They are not a replacement
//          for the library routines: no overlap handling (the ranges must not overlap), no alignment
//          assumption, no allocation. Header-only; restricted subset.
// Authors: Matt Modene (@mattmodene)

#ifndef CIVML_FIXKIT_BYTES_H
#define CIVML_FIXKIT_BYTES_H

#include <stddef.h>
#include <stdint.h>

namespace civml {

// Copies `n` bytes from `src` to `dst`. The ranges must not overlap.
inline void copy_bytes(uint8_t* dst, const uint8_t* src, size_t n) {
    size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        uint32_t w;
        __builtin_memcpy(&w, src + i, 4);
        __builtin_memcpy(dst + i, &w, 4);
    }
    for (; i < n; ++i) {
        dst[i] = src[i];
    }
}

// True when the `n` bytes at `a` equal the `n` bytes at `b`.
inline bool equal_bytes(const uint8_t* a, const uint8_t* b, size_t n) {
    size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        uint32_t x, y;
        __builtin_memcpy(&x, a + i, 4);
        __builtin_memcpy(&y, b + i, 4);
        if (x != y) {
            return false;
        }
    }
    for (; i < n; ++i) {
        if (a[i] != b[i]) {
            return false;
        }
    }
    return true;
}

}  // namespace civml

#endif  // CIVML_FIXKIT_BYTES_H

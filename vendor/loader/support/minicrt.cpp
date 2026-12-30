// support/minicrt.cpp
//
// Purpose: the four memory routines the compiler may call even in a freestanding
//          -nostdlib build (struct copies, zero-initialisation, loop idioms).
//          Linked into every DLL, because the C runtime that normally supplies
//          them is deliberately absent (CML-003 item 6).
// Authors: Matt Modene (@mattmodene)
//
// Built with -ffreestanding (no builtin recognition), so the loops below are
// never rewritten into calls to the functions they implement. The volatile-free
// byte loops are deliberately simple; speed is not the point of this file.

#include <stddef.h>

extern "C" {

void* memcpy(void* dst, const void* src, size_t n) {
    unsigned char* d = static_cast<unsigned char*>(dst);
    const unsigned char* s = static_cast<const unsigned char*>(src);
    while (n--) {
        *d++ = *s++;
    }
    return dst;
}

void* memmove(void* dst, const void* src, size_t n) {
    unsigned char* d = static_cast<unsigned char*>(dst);
    const unsigned char* s = static_cast<const unsigned char*>(src);
    if (d == s || n == 0) {
        return dst;
    }
    if (d < s) {
        while (n--) {
            *d++ = *s++;
        }
    } else {
        d += n;
        s += n;
        while (n--) {
            *--d = *--s;
        }
    }
    return dst;
}

void* memset(void* dst, int value, size_t n) {
    unsigned char* d = static_cast<unsigned char*>(dst);
    const unsigned char byte = static_cast<unsigned char>(value);
    while (n--) {
        *d++ = byte;
    }
    return dst;
}

int memcmp(const void* a, const void* b, size_t n) {
    const unsigned char* x = static_cast<const unsigned char*>(a);
    const unsigned char* y = static_cast<const unsigned char*>(b);
    while (n--) {
        if (*x != *y) {
            return *x < *y ? -1 : 1;
        }
        ++x;
        ++y;
    }
    return 0;
}

}  // extern "C"

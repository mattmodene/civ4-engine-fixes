// lib/fixkit/text.h
//
// Purpose: a fixed-capacity text builder for the log lines of a module. The module DLLs have no C
//          runtime (no snprintf, no strcat) and no heap, so a line is built in a buffer on the stack:
//          `Text<160> t; t.put("code-ready build="); t.put(label); t.put_u32(" sites=", 2);`. Text that
//          does not fit is cut at the capacity, never written past it, and the buffer is always
//          NUL-terminated. Header-only; restricted subset (no allocation, no library call).
// Authors: Matt Modene (@mattmodene)

#ifndef CIVML_FIXKIT_TEXT_H
#define CIVML_FIXKIT_TEXT_H

#include <stdint.h>

namespace civml {

template <uint32_t Capacity>
struct Text {
    static_assert(Capacity >= 2, "a Text holds at least one character and the terminator");

    char     buf[Capacity];
    uint32_t len;

    Text() : buf(), len(0) {}

    // Append a NUL-terminated string; a null pointer appends nothing. A cut leaves what fitted.
    void put(const char* s) {
        if (s == nullptr) {
            return;
        }
        while (*s != '\0' && len + 1 < Capacity) {
            buf[len++] = *s++;
        }
        buf[len] = '\0';
    }

    // Append `key` and then the decimal digits of `v` (`key` may be null for the digits alone).
    void put_u32(const char* key, uint32_t v) {
        put(key);
        char     digits[10];  // 4294967295 has ten digits
        uint32_t n = 0;
        do {
            digits[n++] = static_cast<char>('0' + v % 10u);
            v /= 10u;
        } while (v != 0u);
        while (n != 0u && len + 1 < Capacity) {
            buf[len++] = digits[--n];
        }
        buf[len] = '\0';
    }

    // Append `key` and then `0x` and the eight hex digits of `v` (a test build's addresses, and the RVA the agent-automation
    // module's direct-fill commands log for a located window; no fix module's release code calls it).
    void put_hex(const char* key, uint32_t v) {
        put(key);
        put("0x");
        for (int shift = 28; shift >= 0 && len + 1 < Capacity; shift -= 4) {
            const uint32_t d = (v >> static_cast<uint32_t>(shift)) & 0xFu;
            buf[len++] = static_cast<char>(d < 10u ? '0' + d : 'a' + (d - 10u));
        }
        buf[len] = '\0';
    }

    const char* c_str() const { return buf; }
};

// The one capacity a module uses for every log line it builds: each capacity is a separate instantiation of `put_u32`
// (about 150 bytes of code in a CRT-free DLL), so a module that wants its lines cut at one length names this and
// pays for the instantiation once. A line is cut at the loader's own limit anyway.
using LogText = Text<176>;

// True when the two NUL-terminated strings hold the same characters (a null pointer equals nothing).
inline bool same_text(const char* a, const char* b) {
    if (a == nullptr || b == nullptr) {
        return false;
    }
    while (*a != '\0' && *a == *b) {
        ++a;
        ++b;
    }
    return *a == *b;
}

}  // namespace civml

#endif  // CIVML_FIXKIT_TEXT_H

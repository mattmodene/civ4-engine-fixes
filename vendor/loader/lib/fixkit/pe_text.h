// lib/fixkit/pe_text.h
//
// Purpose: find the `.text` section of a loaded PE image from its own headers in memory, read through an injected view
//          (CML-005 item 1: a fix-kit file, because more than one fix needs it). The minimap's Steam probe uses it to scan the exe's code,
//          and the agent-automation module to check that an entry of the exe's utility interface lies in the exe's code
//          before it calls it. Header only, no platform header, no library call: a module hands in the
//          memory view (the real one reads its own process; a native test gives a fake image).
// Authors: Matt Modene (@mattmodene)

#ifndef CIVML_FIXKIT_PE_TEXT_H
#define CIVML_FIXKIT_PE_TEXT_H

#include <stdint.h>

namespace civml {

// A view of the engine's memory: `view` returns a pointer to `length` readable bytes at the engine address `address`, or null
// when it cannot vouch for that range (an unmapped or null address, a range that wraps). The real view is the module's (the
// game is a 32-bit process); the tests give a fake image.
struct MemoryView {
    const void* (*view)(void* context, uint32_t address, uint32_t length);
    void* context;
};

// A section of an image, as an RVA and a size.
struct TextRange {
    uint32_t rva;
    uint32_t size;
};

namespace pe_detail {
inline uint32_t read16(const uint8_t* p) { return static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8); }
inline uint32_t read32(const uint8_t* p) { return read16(p) | (read16(p + 2) << 16); }
}  // namespace pe_detail

// Finds the `.text` section from the PE headers of the image at `base` (read through `mem`). False, with `*out` untouched,
// when the headers do not parse, the section is absent or empty, or it is not inside the image of `image_size` bytes.
// Every header read lies inside the image's own `image_size` bytes, checked before it is made: the DOS header, the NT
// headers at the PE offset, and the WHOLE section table (its end from the PE offset, the optional header's size, up to
// 65535, and the section count). A corrupt header is refused unread, whatever memory lies past the image.
inline bool find_text_section(const MemoryView& mem, uint32_t base, uint32_t image_size, TextRange* out) {
    using pe_detail::read16;
    using pe_detail::read32;
    if (mem.view == nullptr || out == nullptr || image_size < 0x40) {
        return false;
    }
    const uint8_t* dos = static_cast<const uint8_t*>(mem.view(mem.context, base, 0x40));
    if (dos == nullptr || dos[0] != 'M' || dos[1] != 'Z') {
        return false;
    }
    const uint32_t pe = read32(dos + 0x3c);
    if (pe < 0x40 || pe > 0x1000 || static_cast<uint64_t>(pe) + 24 > image_size) {
        return false;
    }
    const uint8_t* nt = static_cast<const uint8_t*>(mem.view(mem.context, base + pe, 24));
    if (nt == nullptr || nt[0] != 'P' || nt[1] != 'E' || nt[2] != 0 || nt[3] != 0) {
        return false;
    }
    const uint32_t sections = read16(nt + 6), optional = read16(nt + 20);
    if (sections == 0 || sections > 96 || static_cast<uint64_t>(pe) + 24 + optional + 40ull * sections > image_size) {
        return false;
    }
    const uint32_t table = base + pe + 24 + optional;
    for (uint32_t i = 0; i < sections; ++i) {
        const uint8_t* h = static_cast<const uint8_t*>(mem.view(mem.context, table + 40 * i, 40));
        if (h == nullptr) {
            return false;
        }
        const bool is_text = h[0] == '.' && h[1] == 't' && h[2] == 'e' && h[3] == 'x' && h[4] == 't' && h[5] == 0;
        if (!is_text) {
            continue;
        }
        const uint32_t size = read32(h + 8), rva = read32(h + 12);
        if (size == 0 || rva == 0 || static_cast<uint64_t>(rva) + size > image_size) {
            return false;
        }
        *out = {rva, size};
        return true;
    }
    return false;
}

}  // namespace civml

#endif  // CIVML_FIXKIT_PE_TEXT_H

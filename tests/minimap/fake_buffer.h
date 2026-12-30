// tests/minimap/fake_buffer.h
//
// Purpose: a fake engine pixel buffer for the tests of the minimap module's fill (modules/minimap/core/
//          pixel_buffer.h, takeover.h): the holder, the texture and the buffer objects of the engine's layout
//          (docs/minimap-engine-findings.md, "Surface") in a fake engine image (fake_engine.h), the pixel data and
//          the three per-level tables in ONE block as the engine's allocator makes it, every pixel byte
//          0xFF as the engine's create leaves it, and a field of the spec to break each check. The offsets are
//          written out here on purpose: a changed offset in the unit must fail the tests, not follow them.
//          Synthetic; no engine byte appears. Hosted test code, not part of any DLL.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_TESTS_MINIMAP_FAKE_BUFFER_H
#define CIV4CEF_TESTS_MINIMAP_FAKE_BUFFER_H

#include <stdint.h>

#include "tests/minimap/fake_engine.h"

namespace fakeeng {

constexpr uint32_t kHolderAddr = 0x03000000u;
constexpr uint32_t kTextureAddr = 0x03001000u;
constexpr uint32_t kBufferAddr = 0x03002000u;
constexpr uint32_t kDataAddr = 0x03100000u;

// Field offsets: holder + 4 the texture, texture + 0x38 the buffer; the buffer's fields.
constexpr uint32_t kTextureOff = 4, kBufferOff = 0x38, kDataOff = 0x50, kWtabOff = 0x54, kHtabOff = 0x58,
                   kOtabOff = 0x5c, kLevelsOff = 0x60, kBppOff = 0x64, kRevOff = 0x68, kLayersOff = 0x6c;

struct BufferSpec {
    uint32_t w = 8;
    uint32_t h = 4;
    uint32_t bpp = 4;
    uint32_t levels = 1;
    uint32_t layers = 1;
    int32_t  oend_delta = 0;      // the offset table's last entry: w * h * bpp + this
    uint32_t first_offset = 0;    // the offset table's first entry
    int32_t  wtab_shift = 0;      // the width table's place: where the allocator puts it + this
    uint32_t revision = 1;        // the engine sets it to 1 at construction
};

// The addresses of what build() made.
struct BufferAt {
    uint32_t holder = kHolderAddr;
    uint32_t buffer = kBufferAddr;
    uint32_t data = kDataAddr;
    uint32_t pixel_bytes = 0;
    uint32_t block_bytes = 0;
    uint32_t wtab = 0, htab = 0, otab = 0;
};

inline uint32_t round4(uint32_t v) {
    return (v + 3u) & ~3u;
}

// Maps and writes the chain. The pixel bytes are 0xFF; the tables are after them in the same block.
inline BufferAt build_buffer(FakeEngine* fe, const BufferSpec& s) {
    BufferAt a;
    const uint32_t pixels = s.w * s.h * s.bpp;
    a.pixel_bytes = pixels;
    a.block_bytes = round4(pixels) + 3 * 4 * s.levels + 4 + 32;  // the tables: widths, heights, offsets (levels + 1)
    fe->map(kHolderAddr, 0x20);
    fe->map(kTextureAddr, 0x60);
    fe->map(kBufferAddr, 0x80);
    fe->map(kDataAddr, a.block_bytes);
    uint8_t* px = fe->at(kDataAddr, pixels);
    for (uint32_t i = 0; i < pixels; ++i) {
        px[i] = 0xFF;
    }
    a.wtab = kDataAddr + round4(pixels) + static_cast<uint32_t>(s.wtab_shift);
    a.htab = kDataAddr + round4(pixels) + 4 * s.levels;
    a.otab = a.htab + 4 * s.levels;
    fe->put32(kHolderAddr + kTextureOff, kTextureAddr);
    fe->put32(kTextureAddr + kBufferOff, kBufferAddr);
    fe->put32(kBufferAddr + kDataOff, kDataAddr);
    fe->put32(kBufferAddr + kWtabOff, a.wtab);
    fe->put32(kBufferAddr + kHtabOff, a.htab);
    fe->put32(kBufferAddr + kOtabOff, a.otab);
    fe->put32(kBufferAddr + kLevelsOff, s.levels);
    fe->put32(kBufferAddr + kBppOff, s.bpp);
    fe->put32(kBufferAddr + kRevOff, s.revision);
    fe->put32(kBufferAddr + kLayersOff, s.layers);
    fe->put32(a.wtab, s.w);
    fe->put32(a.htab, s.h);
    fe->put32(a.otab, s.first_offset);
    fe->put32(a.otab + 4, static_cast<uint32_t>(static_cast<int32_t>(pixels) + s.oend_delta));
    return a;
}

}  // namespace fakeeng

#endif  // CIV4CEF_TESTS_MINIMAP_FAKE_BUFFER_H

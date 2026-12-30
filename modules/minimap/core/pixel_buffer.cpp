// modules/minimap/core/pixel_buffer.cpp
//
// Purpose: implementation of pixel_buffer.h. Portable, restricted subset: no platform header, no library call.
// Authors: Matt Modene (@mattmodene)

#include "modules/minimap/core/pixel_buffer.h"

namespace civ4cef {
namespace minimap {

namespace {

constexpr uint32_t kTextureField = 4;     // holder + 4: the texture
constexpr uint32_t kBufferField = 0x38;   // texture + 0x38: the pixel buffer
constexpr uint32_t kData = 0x50;
constexpr uint32_t kWidthTable = 0x54;
constexpr uint32_t kHeightTable = 0x58;
constexpr uint32_t kOffsetTable = 0x5c;
constexpr uint32_t kLevels = 0x60;
constexpr uint32_t kBppField = 0x64;
constexpr uint32_t kRevision = 0x68;
constexpr uint32_t kLayers = 0x6c;
constexpr uint32_t kFieldsEnd = kLayers + 4;  // the last field's end

}  // namespace

const char* buffer_refusal_word(BufferRefusal r) {
    switch (r) {
        case BufferRefusal::None: return "none";
        case BufferRefusal::HolderNull: return "holder-null";
        case BufferRefusal::TextureUnreadable: return "texture-unreadable";
        case BufferRefusal::TextureNull: return "texture-null";
        case BufferRefusal::BufferUnreadable: return "buffer-unreadable";
        case BufferRefusal::BufferNull: return "buffer-null";
        case BufferRefusal::FieldsUnreadable: return "buffer-fields-unreadable";
        case BufferRefusal::TablesUnreadable: return "buffer-tables-unreadable";
        case BufferRefusal::Levels: return "buffer-levels";
        case BufferRefusal::Layers: return "buffer-layers";
        case BufferRefusal::BytesPerTexel: return "buffer-bpp";
        case BufferRefusal::SizeDiffers: return "buffer-size-differs";
        case BufferRefusal::Offsets: return "buffer-offsets";
        case BufferRefusal::Layout: return "buffer-layout";
        case BufferRefusal::NotWritable: return "buffer-not-writable";
    }
    return "unknown";
}

BufferRefusal read_pixel_buffer(const EngineMemory& mem, const EngineWrite& write, uint32_t holder,
                                const BufferPlan& plan, PixelBuffer* out) {
    if (out == nullptr) {
        return BufferRefusal::NotWritable;
    }
    if (holder == 0) {
        return BufferRefusal::HolderNull;
    }
    uint32_t texture = 0;
    if (holder > 0xFFFFFFFFu - kTextureField || !read_engine_word(mem, holder + kTextureField, &texture)) {
        return BufferRefusal::TextureUnreadable;
    }
    if (texture == 0) {
        return BufferRefusal::TextureNull;
    }
    uint32_t buffer = 0;
    if (texture > 0xFFFFFFFFu - kBufferField || !read_engine_word(mem, texture + kBufferField, &buffer)) {
        return BufferRefusal::BufferUnreadable;
    }
    if (buffer == 0) {
        return BufferRefusal::BufferNull;
    }
    if (buffer > 0xFFFFFFFFu - kFieldsEnd) {
        return BufferRefusal::FieldsUnreadable;
    }
    uint32_t data = 0, wtab = 0, htab = 0, otab = 0, levels = 0, bpp = 0, layers = 0;
    if (!read_engine_word(mem, buffer + kData, &data) || !read_engine_word(mem, buffer + kWidthTable, &wtab) ||
        !read_engine_word(mem, buffer + kHeightTable, &htab) || !read_engine_word(mem, buffer + kOffsetTable, &otab) ||
        !read_engine_word(mem, buffer + kLevels, &levels) || !read_engine_word(mem, buffer + kBppField, &bpp) ||
        !read_engine_word(mem, buffer + kLayers, &layers)) {
        return BufferRefusal::FieldsUnreadable;
    }
    if (levels != 1) {
        return BufferRefusal::Levels;
    }
    if (layers != 1) {
        return BufferRefusal::Layers;
    }
    if (bpp != 3 && bpp != 4) {
        return BufferRefusal::BytesPerTexel;
    }
    uint32_t w0 = 0, h0 = 0, o0 = 0, oend = 0;
    if (!read_engine_word(mem, wtab, &w0) || !read_engine_word(mem, htab, &h0) || !read_engine_word(mem, otab, &o0) ||
        otab > 0xFFFFFFFFu - 4u || !read_engine_word(mem, otab + 4u, &oend)) {
        return BufferRefusal::TablesUnreadable;
    }
    if (w0 != plan.tex_w || h0 != plan.tex_h || w0 < plan.img_w || h0 < plan.img_h) {
        return BufferRefusal::SizeDiffers;
    }
    if (o0 != 0 || static_cast<uint64_t>(oend) != static_cast<uint64_t>(w0) * h0 * bpp) {
        return BufferRefusal::Offsets;
    }
    // The allocator's layout: the width table follows the (4-byte rounded) pixel data, then the height table,
    // then the offset table, one word a level each. Arithmetic mod 2^32, as the addresses are.
    const uint32_t data_bytes = (oend + 3u) & ~3u;
    if (data == 0 || wtab != data + data_bytes || htab != wtab + 4u || otab != htab + 4u) {
        return BufferRefusal::Layout;
    }
    void* pixels = write.writable != nullptr ? write.writable(write.context, data, oend) : nullptr;
    void* rev = write.writable != nullptr ? write.writable(write.context, buffer + kRevision, 4) : nullptr;
    if (pixels == nullptr || rev == nullptr || (buffer + kRevision) % 4u != 0) {
        return BufferRefusal::NotWritable;
    }
    out->pixels = static_cast<uint8_t*>(pixels);
    out->bytes = oend;
    out->width = w0;
    out->height = h0;
    out->bpp = bpp;
    out->revision = static_cast<uint32_t*>(rev);
    return BufferRefusal::None;
}

void bump_revision(const PixelBuffer& buffer) {
    __atomic_add_fetch(buffer.revision, 1u, __ATOMIC_RELEASE);
}

}  // namespace minimap
}  // namespace civ4cef

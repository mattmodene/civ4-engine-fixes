// modules/minimap/core/direct_create.cpp
//
// Purpose: implementation of direct_create.h. Restricted subset: no library call, no allocation, no global
//          constructor, no platform header, no hooking code.
// Authors: Matt Modene (@mattmodene)

#include "modules/minimap/core/direct_create.h"

namespace civ4cef {
namespace minimap {

namespace {

bool word_in_image(const ImageRange& image, uint32_t address) {
    return address >= image.base && address - image.base < image.size && image.size - (address - image.base) >= 4;
}

// A writable, 4-aligned word in engine memory, or null.
uint32_t* word_slot(const EngineWrite& write, uint32_t address) {
    if (write.writable == nullptr || address == 0 || (address & 3u) != 0 || address + 4u < address) {
        return nullptr;
    }
    return static_cast<uint32_t*>(write.writable(write.context, address, 4));
}

// One reference taken on the object at `object` (its count is the word at +4), as the engine's interlocked increment.
bool add_ref(const EngineWrite& write, uint32_t object) {
    uint32_t* count = word_slot(write, object + 4u);
    if (count == nullptr) {
        return false;
    }
    __atomic_add_fetch(count, 1u, __ATOMIC_SEQ_CST);
    return true;
}

// One reference dropped, and the object's destructor called at zero, as the engine's own release.
void release_ref(const DirectCalls& calls, const EngineWrite& write, uint32_t object) {
    uint32_t* count = word_slot(write, object + 4u);
    if (count != nullptr && __atomic_sub_fetch(count, 1u, __ATOMIC_SEQ_CST) == 0u) {
        calls.destroy(calls.context, object);
    }
}

// Reads `abs` or the target of `rel32` at `offset` of a window of the set; a refusal is returned as is.
FollowRefusal operand_of(const EngineMemory& mem, const WindowRef& w, uint32_t offset, OperandKind kind, uint32_t* out) {
    if (!w.ready || w.window == nullptr) {
        return FollowRefusal::NotReady;
    }
    return read_operand(mem, *w.window, w.address, offset, kind, out);
}

}  // namespace

const char* follow_refusal_word(FollowRefusal r) {
    switch (r) {
        case FollowRefusal::None: return "none";
        case FollowRefusal::NotReady: return "follow-window-not-ready";
        case FollowRefusal::Unreadable: return "follow-window-unreadable";
        case FollowRefusal::NotMasked: return "follow-operand-not-masked";
        case FollowRefusal::OutsideImage: return "follow-operand-outside-image";
        case FollowRefusal::TargetMismatch: return "follow-target-mismatch";
        case FollowRefusal::AllocDisagree: return "follow-alloc-disagree";
        case FollowRefusal::GlobalMismatch: return "follow-global-mismatch";
    }
    return "unknown";
}

const char* direct_refusal_word(DirectRefusal r) {
    switch (r) {
        case DirectRefusal::None: return "none";
        case DirectRefusal::HolderUnreadable: return "holder-unwritable";
        case DirectRefusal::NoAddressSpace: return "no-address-space";
        case DirectRefusal::AllocFailed: return "alloc-failed";
        case DirectRefusal::ConstructFailed: return "construct-failed";
        case DirectRefusal::BufferShape: return "pixel-buffer-shape";
        case DirectRefusal::BufferNotWritable: return "buffer-not-writable";
        case DirectRefusal::ManagerNull: return "texture-manager-null";
        case DirectRefusal::TextureFailed: return "texture-create-failed";
        case DirectRefusal::TextureKind: return "texture-kind";
    }
    return "unknown";
}

FollowRefusal read_operand(const EngineMemory& mem, const CivmlWindow& window, uint32_t address, uint32_t offset,
                           OperandKind kind, uint32_t* out) {
    if (out == nullptr || window.mask == nullptr || mem.view == nullptr || address == 0 || window.length < 4 ||
        offset > window.length - 4) {
        return FollowRefusal::Unreadable;
    }
    const uint8_t* live = static_cast<const uint8_t*>(mem.view(mem.context, address, window.length));
    if (live == nullptr) {
        return FollowRefusal::Unreadable;
    }
    for (uint32_t k = 0; k < 4; ++k) {
        if (window.mask[offset + k] != 0u) {
            return FollowRefusal::NotMasked;
        }
    }
    const uint32_t value = static_cast<uint32_t>(live[offset]) | (static_cast<uint32_t>(live[offset + 1]) << 8) |
                           (static_cast<uint32_t>(live[offset + 2]) << 16) | (static_cast<uint32_t>(live[offset + 3]) << 24);
    *out = kind == OperandKind::Rel32 ? address + offset + 4u + value : value;  // modulo 2^32, as the processor adds
    return FollowRefusal::None;
}

FollowRefusal follow_direct(const EngineMemory& mem, const ImageRange& image, const DirectWindows& w, DirectAddrs* out) {
    if (out == nullptr) {
        return FollowRefusal::NotReady;
    }
    DirectAddrs a = {};
    uint32_t    tail_alloc = 0, mgr_alloc = 0, glob = 0, fill = 0, ctor = 0, wrap = 0, manager = 0, factory = 0, kind = 0;
    FollowRefusal r;
    if ((r = operand_of(mem, w.tail, kTailFormat, OperandKind::Absolute, &a.format)) != FollowRefusal::None ||
        (r = operand_of(mem, w.tail, kTailAlloc, OperandKind::Rel32, &tail_alloc)) != FollowRefusal::None ||
        (r = operand_of(mem, w.tail, kTailCtor, OperandKind::Rel32, &ctor)) != FollowRefusal::None ||
        (r = operand_of(mem, w.tail, kTailWrap, OperandKind::Rel32, &wrap)) != FollowRefusal::None ||
        (r = operand_of(mem, w.tail, kTailGlobal, OperandKind::Absolute, &glob)) != FollowRefusal::None ||
        (r = operand_of(mem, w.tail, kTailFill, OperandKind::Rel32, &fill)) != FollowRefusal::None ||
        (r = operand_of(mem, w.wrap, kWrapManager, OperandKind::Rel32, &manager)) != FollowRefusal::None ||
        (r = operand_of(mem, w.wrap, kWrapName, OperandKind::Absolute, &a.name)) != FollowRefusal::None ||
        (r = operand_of(mem, w.wrap, kWrapFactory, OperandKind::Rel32, &factory)) != FollowRefusal::None ||
        (r = operand_of(mem, w.wrap, kWrapClass, OperandKind::Absolute, &a.desc)) != FollowRefusal::None ||
        (r = operand_of(mem, w.wrap, kWrapKindOf, OperandKind::Rel32, &kind)) != FollowRefusal::None ||
        (r = operand_of(mem, w.manager, kManagerAlloc, OperandKind::Rel32, &mgr_alloc)) != FollowRefusal::None) {
        return r;
    }
    if (!word_in_image(image, a.format) || !word_in_image(image, a.name) || !word_in_image(image, a.desc)) {
        return FollowRefusal::OutsideImage;
    }
    // The tail names the constructor, the wrap and the fill; the wrap names the getter, the factory and the kind-of
    // test; each must be the address the callee's own verified window gave.
    if (ctor != w.ctor.address || !w.ctor.ready || wrap != w.wrap.address || manager != w.manager.address ||
        !w.manager.ready || factory != w.factory.address || !w.factory.ready || kind != w.kind_of.address ||
        !w.kind_of.ready || fill != w.fill_address) {
        return FollowRefusal::TargetMismatch;
    }
    // The allocation routine has no window of this table (the loader's own S4 window covers it), so two windows
    // that both name it are its cross-check.
    if (tail_alloc != mgr_alloc) {
        return FollowRefusal::AllocDisagree;
    }
    if (glob != w.terrain_global) {
        return FollowRefusal::GlobalMismatch;
    }
    a.alloc = tail_alloc;
    a.ctor = ctor;
    a.manager = manager;
    a.factory = factory;
    a.kind_of = kind;
    *out = a;
    return FollowRefusal::None;
}

DirectRefusal direct_make(const DirectCalls& calls, const EngineMemory& mem, const EngineWrite& write, uint32_t holder,
                          const SizePlan& plan) {
    uint32_t* const slot = word_slot(write, holder + 4u);
    if (holder == 0 || slot == nullptr) {
        return DirectRefusal::HolderUnreadable;
    }
    if (!calls.reserve(calls.context, plan.bytes)) {
        return DirectRefusal::NoAddressSpace;
    }
    const uint32_t buffer = calls.alloc(calls.context, kPixelBufferObjectBytes);
    if (buffer == 0) {
        return DirectRefusal::AllocFailed;
    }
    if (calls.construct(calls.context, buffer, plan.tex_w, plan.tex_h) != buffer) {
        return DirectRefusal::ConstructFailed;  // an object of unknown state: nothing safe to release
    }
    if (!add_ref(write, buffer)) {  // the stock create's interlocked increment of +4: the count is one from here
        // The constructed buffer (count 0, up to 64 MiB of storage) has no other holder: destroy it, or it leaks.
        calls.destroy(calls.context, buffer);
        return DirectRefusal::BufferNotWritable;
    }
    // The shape the engine's constructor must have made: one level, one layer, 3 or 4 bytes a texel, level 0 exactly
    // the planned texture, storage present. (The fill checks the layout again, whoever made the buffer.)
    uint32_t data = 0, wtab = 0, htab = 0, w = 0, h = 0, levels = 0, bpp = 0, layers = 0;
    const bool shaped = read_engine_word(mem, buffer + 0x50u, &data) && read_engine_word(mem, buffer + 0x54u, &wtab) &&
                        read_engine_word(mem, buffer + 0x58u, &htab) && read_engine_word(mem, buffer + 0x60u, &levels) &&
                        read_engine_word(mem, buffer + 0x64u, &bpp) && read_engine_word(mem, buffer + 0x6cu, &layers) &&
                        read_engine_word(mem, wtab, &w) && read_engine_word(mem, htab, &h) && data != 0 && levels == 1 &&
                        layers == 1 && (bpp == 3 || bpp == 4) && w == plan.tex_w && h == plan.tex_h;
    if (!shaped) {
        release_ref(calls, write, buffer);
        return DirectRefusal::BufferShape;
    }
    // The all-ones clear the stock create makes: bpp * width * height bytes from the pixel base, a word at a time. The
    // offset table is read first (as the fill reads it): the first level's offset is 0, so the clear starts at the pixel
    // base, and the last entry is the level's size, bytes. The plan's own total is the bound.
    const uint64_t bytes64 = static_cast<uint64_t>(bpp) * plan.tex_w * plan.tex_h;
    uint32_t       otab = 0, first = 0, last = 0;
    const bool     table = read_engine_word(mem, buffer + 0x5cu, &otab) && read_engine_word(mem, otab, &first) &&
                       read_engine_word(mem, otab + 4u, &last) && first == 0 && last == bytes64;
    if (bytes64 > plan.bytes || !table) {
        release_ref(calls, write, buffer);
        return DirectRefusal::BufferShape;
    }
    const uint32_t bytes = static_cast<uint32_t>(bytes64);
    uint8_t* const pixels = static_cast<uint8_t*>(write.writable(write.context, data, bytes));
    if (pixels == nullptr) {
        release_ref(calls, write, buffer);
        return DirectRefusal::BufferNotWritable;
    }
    uint32_t i = 0;
    for (; i + 4 <= bytes; i += 4) {
        const uint32_t ones = 0xFFFFFFFFu;
        __builtin_memcpy(pixels + i, &ones, 4);
    }
    for (; i < bytes; ++i) {
        pixels[i] = 0xFFu;
    }
    // The wrap, in its three calls.
    const uint32_t manager = calls.texture_manager(calls.context);
    if (manager == 0) {
        release_ref(calls, write, buffer);
        return DirectRefusal::ManagerNull;
    }
    const uint32_t made = calls.make_texture(calls.context, manager, buffer);
    if (made == 0) {  // the device refused: the stock wrap would now write through null
        release_ref(calls, write, buffer);
        return DirectRefusal::TextureFailed;
    }
    const uint32_t texture = calls.kind_of(calls.context, made);
    uint32_t*      count = texture != 0 ? word_slot(write, texture + 4u) : nullptr;
    uint8_t*       flag = texture != 0 ? static_cast<uint8_t*>(write.writable(write.context, texture + kTextureStaticFlag, 1)) : nullptr;
    if (texture == 0 || count == nullptr || flag == nullptr) {
        add_ref(write, made);  // a count of 0 would never be released: one up, one down, and a zero deletes it
        release_ref(calls, write, made);
        release_ref(calls, write, buffer);
        return texture == 0 ? DirectRefusal::TextureKind : DirectRefusal::BufferNotWritable;
    }
    // The swap into the holder, with the engine's counts: the old texture released (destroyed at zero), the new one stored
    // and held once. Then the byte the wrap clears, and our own reference on the buffer dropped (the texture keeps one).
    const uint32_t old = *slot;
    if (old != texture) {
        if (old != 0) {
            release_ref(calls, write, old);
        }
        *slot = texture;
        __atomic_add_fetch(count, 1u, __ATOMIC_SEQ_CST);
    }
    *flag = 0;
    release_ref(calls, write, buffer);
    return DirectRefusal::None;
}

}  // namespace minimap
}  // namespace civ4cef

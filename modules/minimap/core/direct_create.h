// modules/minimap/core/direct_create.h
//
// Purpose: the direct texture create of FIX-001 items 11 to 13 ("Direct create and the engine-bound
//          oracle") as a portable unit: the module makes the planned texture itself, with the engine's own routines,
//          instead of running the engine's create at a changed scale. Two parts:
//            1. `follow_direct`: from the live bytes of the verified create-tail, texture-wrap and texture-manager
//               windows, read the operands the direct create needs (the pixel-format record, the allocation routine,
//               the texture name and class descriptor) and cross-check every call target and the terrain global
//               against the windows that were verified for the callees. Nothing is hard-coded: an operand that is not
//               a wildcard of its window, lies outside the exe image or disagrees with a verified callee is a named
//               refusal and the direct path stays unbound.
//            2. `direct_make`: the engine's create tail, with the wrap split into its three calls so that a null from
//               the texture factory (the device refusing the texture, the one failure the stock wrap faults on) is a
//               refusal and not a crash. Every refusal releases what it made and leaves the holder as it found it.
//          All engine memory goes through the injected EngineMemory and EngineWrite views and every engine call
//          through DirectCalls, with engine pointers as 32-bit words, so the native tests drive it with a fake engine
//          and the unit holds no platform header and no hooking code. The calling conventions are the glue's
//          (modules/minimap/engine_glue.cpp), read from the GOG exe: the allocation routine is cdecl, the pixel-buffer
//          constructor thiscall (five arguments, callee-pop), the texture-manager getter cdecl with no arguments, the
//          factory fastcall-shaped (format preferences in ecx, the name in edx, three stack words, callee-pop) and the
//          kind-of test thiscall (one argument, callee-pop).
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_MINIMAP_DIRECT_CREATE_H
#define CIV4CEF_MINIMAP_DIRECT_CREATE_H

#include <stdint.h>

#include "modules/minimap/core/engine_inputs.h"
#include "modules/minimap/core/pixel_buffer.h"
#include "modules/minimap/core/size_policy.h"
#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace minimap {

// Where, in each published window, the operand the direct create reads lies (the start of its 4 bytes; GOG layout,
// held by the window's mask and hash, so every build that verifies the window has the same offsets).
constexpr uint32_t kTailFormat = 0x01;   // absolute: the static pixel-format record
constexpr uint32_t kTailAlloc = 0x11;    // rel32: the engine's allocation routine
constexpr uint32_t kTailCtor = 0x36;     // rel32: the pixel-buffer constructor
constexpr uint32_t kTailWrap = 0x8e;     // rel32: the texture wrap
constexpr uint32_t kTailGlobal = 0xb3;   // absolute: the terrain-graphics global
constexpr uint32_t kTailFill = 0xd6;     // rel32: the fill
constexpr uint32_t kWrapManager = 0x13;  // rel32: the texture-manager getter
constexpr uint32_t kWrapName = 0x1b;     // absolute: the texture name (data; its address is the factory's name argument)
constexpr uint32_t kWrapFactory = 0x20;  // rel32: the texture factory
constexpr uint32_t kWrapClass = 0x2d;    // absolute: the texture class descriptor
constexpr uint32_t kWrapKindOf = 0x34;   // rel32: the kind-of test
constexpr uint32_t kManagerAlloc = 0x26; // rel32: the allocation routine again (the cross-check of kTailAlloc)

enum class OperandKind : uint32_t { Absolute = 0, Rel32 };

enum class FollowRefusal : uint32_t {
    None = 0,
    NotReady,         // a window of the set has not been verified
    Unreadable,       // a window's live bytes cannot be viewed, or it has no mask or is too short for the operand
    NotMasked,        // the operand's four bytes are not all wildcards of the window
    OutsideImage,     // an absolute operand does not lie in the exe image
    TargetMismatch,   // a call target is not the address its callee's verified window gave
    AllocDisagree,    // the two windows that name the allocation routine name different ones
    GlobalMismatch,   // the terrain global the create names is not the one the fill window gave
};
const char* follow_refusal_word(FollowRefusal r);

// A verified window of the set: the window, and where its first byte is in the exe.
struct WindowRef {
    const CivmlWindow* window;
    uint32_t           address;
    bool               ready;
};

struct DirectWindows {
    WindowRef tail, wrap, ctor, factory, manager, kind_of;
    uint32_t  fill_address;     // the verified fill's first byte
    uint32_t  terrain_global;   // G, from the fill window (Shell::locate)
};

// What the direct create reads from the live windows (every one inside the exe image; the four function addresses
// are the verified callee windows' own).
struct DirectAddrs {
    uint32_t format;   // the static pixel-format record
    uint32_t alloc;    // the allocation routine
    uint32_t name;     // the texture name (data)
    uint32_t desc;     // the texture class descriptor (data)
    uint32_t ctor, manager, factory, kind_of;
};

// The 4-byte operand at `offset` of the window whose first byte is at `address`, read from live memory. For
// Rel32 the call or jump target (the address after the operand plus the signed displacement). The window must
// have a mask that wildcards all four bytes. `*out` is untouched on a refusal.
FollowRefusal read_operand(const EngineMemory& mem, const CivmlWindow& window, uint32_t address, uint32_t offset,
                           OperandKind kind, uint32_t* out);

FollowRefusal follow_direct(const EngineMemory& mem, const ImageRange& image, const DirectWindows& w, DirectAddrs* out);

// ---- the make

// The engine routines of the make, as typed calls with engine pointers as words. The glue binds each to the verified
// address with its convention; the tests give fakes.
struct DirectCalls {
    void*    context;
    uint32_t (*alloc)(void* context, uint32_t bytes);                                  // the allocation routine; 0 on failure
    uint32_t (*construct)(void* context, uint32_t self, uint32_t width, uint32_t height);  // the constructor, levels 1, faces 1; returns self
    uint32_t (*texture_manager)(void* context);                                         // the singleton
    uint32_t (*make_texture)(void* context, uint32_t manager, uint32_t pixels);        // the factory (no preferences, the name, flags 0); 0 on failure
    uint32_t (*kind_of)(void* context, uint32_t object);                                // the object or 0
    void     (*destroy)(void* context, uint32_t object);                                // the object's first virtual function with 1
    bool     (*reserve)(void* context, uint32_t bytes);                                 // address space for the buffer is available
};

// The size of the engine's pixel-buffer object, and the byte of the texture the wrap clears.
constexpr uint32_t kPixelBufferObjectBytes = 0x70;
constexpr uint32_t kTextureStaticFlag = 0x3c;

enum class DirectRefusal : uint32_t {
    None = 0,
    HolderUnreadable,    // the holder, or its texture word, cannot be read or written
    NoAddressSpace,      // the buffer's bytes cannot be reserved
    AllocFailed,         // the allocation returned 0
    ConstructFailed,     // the constructor did not return the object
    BufferShape,         // the made buffer is not one level, one layer, 3 or 4 bytes a texel, exactly the planned size
    BufferNotWritable,   // the buffer's pixels or a reference count cannot be written
    ManagerNull,         // the texture-manager singleton is 0
    TextureFailed,       // the factory returned 0 (the device refused the texture)
    TextureKind,         // the made object is not a texture
};
const char* direct_refusal_word(DirectRefusal r);

// Makes the texture of `plan` and stores it in the holder at +4, as the stock create does. On None the holder holds the
// new texture (one reference; the old texture released), the texture owns the buffer (one reference, ours dropped),
// every texel byte is 0xFF and the texture's +0x3c byte is clear; the caller then draws the whole image. On any
// refusal everything made is released and the holder is as it was.
DirectRefusal direct_make(const DirectCalls& calls, const EngineMemory& mem, const EngineWrite& write, uint32_t holder,
                          const SizePlan& plan);

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_MINIMAP_DIRECT_CREATE_H

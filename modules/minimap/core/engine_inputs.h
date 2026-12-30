// modules/minimap/core/engine_inputs.h
//
// Purpose: how the minimap module reads the engine's inputs to the lightmap (FIX-001 Recommended Design, parts 1,
//          2 and 4) as a portable unit. Two steps, both through an injected view of the engine's memory, so the
//          native tests drive them against a fake engine image and the unit includes no platform header:
//            1. locate_globals: the addresses of the terrain-graphics global (G) and the scale global (S), read
//               from the two operands that the published fill signature window already masks, in the bytes of
//               the window the loader matched. Never a hard-coded address: the two builds differ in them and
//               share one window (same mask, same hash).
//            2. read_engine_inputs: from G, the terrain geometry, the three sun vectors and the height array,
//               with every structural check of part 4 a distinct refusal.
//          It only reads. It writes no engine memory, calls no engine function and places no hook; a refusal
//          returns a reason and leaves the caller's output as it was, so the module can answer with the stock
//          behaviour and one log line and never holds half an answer.
// Authors: Matt Modene (@mattmodene)
//
// The two operands (docs/minimap-engine-findings.md, "Per-build facts"; [binary: GOG exe]): the findings give the
// offsets of the INSTRUCTIONS in the fill function, +0x51 for the one that reads the scale global (a three-byte
// opcode) and +0x72 for the one that loads the terrain-graphics global (a two-byte opcode), and "the operand" of
// each is the 4-byte absolute address that follows its opcode: +0x54 and +0x74. Those two positions are exactly
// two of the nine wildcard runs of the published mask (signatures/*/minimap-fill.sighash), in both builds, and
// locate_globals refuses a window whose mask does not wildcard them (OperandNotMasked), so a regenerated window
// that moved them would refuse, not read the wrong bytes. The window hash is the same in both builds, so the
// positions are the same.
//
// The engine objects, by field offset ([binary: GOG exe], confirmed on Steam by the diagnostic runs of
// 2026-12-01): P = [G] is the terrain-graphics object; its field +0x8c is the holder, whose field +0x4 is the
// terrain heightfield T; T holds the cell sizes (+0x44, +0x48), the height scale (+0x4c), the vertex counts A and
// B (+0x50, +0x54), the height array (+0x58, one unsigned byte per vertex, stride A) and the normal cache (+0x5c);
// T's field +0x0 is the scene node, whose +0x88 and +0x8c are the node origin; P's field +0xac is the light
// holder, whose first word is the light, holding ambient (+0xe0), diffuse (+0xec) and direction (+0x108), three
// floats each. The scale global S is read as its raw 32 bits: whether it holds a whole number or a float is the
// size policy's question, not this unit's.

#ifndef CIV4CEF_MINIMAP_ENGINE_INPUTS_H
#define CIV4CEF_MINIMAP_ENGINE_INPUTS_H

#include <stddef.h>
#include <stdint.h>

#include "vendor/loader/lib/fixkit/pe_text.h"
#include "modules/minimap/core/lightmap.h"
#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace minimap {

// Where, in the published fill window, the 4-byte absolute address of each global lies.
constexpr uint32_t kScaleOperandOffset = 0x54;
constexpr uint32_t kTerrainOperandOffset = 0x74;

// A view of the engine's memory: the shared view of vendor/loader/lib/fixkit/pe_text.h (`view` returns a pointer to `length` readable
// bytes at the engine address `address`, or null when it cannot vouch for that range). The bytes stay valid for the
// duration of one fill. The real view is the module's (it is a 32-bit process); the tests give a fake image.
using EngineMemory = civml::MemoryView;

// The 32-bit little-endian word at engine address `address`; false when the memory cannot show it (no view, a null address, a
// word that would wrap, or a view that does not vouch for the range). The one reader every unit of the module uses.
bool read_engine_word(const EngineMemory& mem, uint32_t address, uint32_t* out);

// The exe's image in memory (CivmlHostInfo.exe_base and exe_image_size): the range an operand must point into.
struct ImageRange {
    uint32_t base;
    uint32_t size;
};

// The two engine globals, as addresses of the exe's data.
struct Globals {
    uint32_t terrain;  // G: the address of the pointer to the terrain-graphics object
    uint32_t scale;    // S: the address of the scale
};

// Everything one fill reads. `heights` points into the engine's memory (a * b bytes), valid for the fill.
struct EngineInputs {
    Geometry       geometry;
    Light          light;
    const uint8_t* heights;
    uint32_t       scale_bits;  // the scale global's 32 bits, unclassified
    uint32_t       terrain_object;  // the terrain object T's address (the test build's oracle calls the engine's sampler with it)
};

// Why the inputs are refused: each a distinct, loggable reason (`input_refusal_word`). The order is the order of
// the checks, except that the height array is viewed last (HeightsUnreadable), after the counts are known to be
// sane. VertexCount to SunDirection are the lightmap's own (check_inputs) under the same words.
enum class InputRefusal : uint32_t {
    None = 0,
    // finding the globals
    NoWindow,                   // the fill window has not been verified, or the loader gave no address for it
    WindowUnreadable,           // the matched window's bytes cannot be viewed
    WindowTooShort,             // the window ends before an operand does, or has no mask
    OperandNotMasked,           // an operand's four bytes are not all wildcards in the mask
    TerrainOperandOutsideImage, // G's address is not inside the exe image
    ScaleOperandOutsideImage,   // S's address is not inside the exe image
    OperandsEqual,              // G and S are the same address
    // reading from G
    GlobalUnreadable,           // the word at G cannot be read
    GraphicsNull,               // the terrain-graphics object pointer is 0
    HolderUnreadable,           // P's holder field cannot be read
    HolderNull,
    TerrainUnreadable,          // the holder's terrain pointer, or a field of the terrain, cannot be read
    TerrainNull,
    NodeUnreadable,             // the scene node pointer, or its origin, cannot be read
    NodeNull,
    LightHolderUnreadable,
    LightHolderNull,
    LightUnreadable,            // the light pointer, or a field of the light, cannot be read
    LightNull,
    ScaleUnreadable,            // the word at S cannot be read
    HeightsNull,                // the height array pointer is 0
    NormalCacheSet,             // the engine's normal-cache pointer is not 0 on entry (freeing it is not done here)
    // the values (the lightmap's check_inputs)
    VertexCount,
    CellSize,
    HeightScale,
    Origin,
    Light,
    SunDirection,
    HeightsUnreadable,          // the height array (a * b bytes) cannot be viewed
};

// The refusal as a short lower-case token for the log (`terrain-null`, `sun-direction`, ...); `none` for None.
const char* input_refusal_word(InputRefusal r);

// True when the window has a mask and its four bytes at `offset` are all wildcards, as an operand's must be.
bool fill_operand_masked(const CivmlWindow& window, uint32_t offset);

// Finds G and S. `window_address` is the engine address of the first byte of the matched fill window (what the
// loader's site verification returned), `window` the published window. Reads the window's bytes through `mem`,
// requires the mask to wildcard both operands, takes each operand's little-endian value and requires it to point
// inside `image` (all four bytes of the pointed-to word). On any refusal `*out` is untouched.
InputRefusal locate_globals(const EngineMemory& mem, const CivmlWindow& window, uint32_t window_address,
                            const ImageRange& image, Globals* out);

// Reads one fill's inputs through G and S and applies every structural check. On any refusal `*out` is
// untouched; on None it holds the whole answer. Reads only.
InputRefusal read_engine_inputs(const EngineMemory& mem, const Globals& globals, EngineInputs* out);

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_MINIMAP_ENGINE_INPUTS_H

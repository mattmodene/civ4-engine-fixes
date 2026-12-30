// modules/minimap/core/engine_inputs.cpp
//
// Purpose: implementation of engine_inputs.h. Restricted subset: no library call, no allocation, no global
//          constructor, no platform header. Reads the engine only through the EngineMemory it is given.
// Authors: Matt Modene (@mattmodene)

#include "modules/minimap/core/engine_inputs.h"

#include "vendor/loader/lib/fixkit/fmath.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace minimap {

namespace {

// Field offsets (engine_inputs.h, "The engine objects").
constexpr uint32_t kHolderOffset = 0x8c;       // of the terrain-graphics object: the holder
constexpr uint32_t kTerrainOffset = 0x4;       // of the holder: the terrain heightfield
constexpr uint32_t kLightHolderOffset = 0xac;  // of the terrain-graphics object: the light holder
constexpr uint32_t kCellX = 0x44, kCellY = 0x48, kHeightScale = 0x4c, kVerticesA = 0x50, kVerticesB = 0x54,
                   kHeights = 0x58, kNormalCache = 0x5c;  // of the terrain
constexpr uint32_t kNode = 0x0;                // of the terrain: the scene node
constexpr uint32_t kOriginX = 0x88, kOriginY = 0x8c;  // of the node
constexpr uint32_t kAmbient = 0xe0, kDiffuse = 0xec, kDirection = 0x108;  // of the light, three floats each

// The word `offset` bytes past `base`; false when the address wraps or the memory cannot show it.
bool read32_at(const EngineMemory& mem, uint32_t base, uint32_t offset, uint32_t* out) {
    if (base > 0xFFFFFFFFu - offset) {
        return false;
    }
    return read_engine_word(mem, base + offset, out);
}

bool read_float_at(const EngineMemory& mem, uint32_t base, uint32_t offset, float* out) {
    uint32_t bits = 0;
    if (!read32_at(mem, base, offset, &bits)) {
        return false;
    }
    *out = float_from_bits(bits);
    return true;
}

bool read_three(const EngineMemory& mem, uint32_t base, uint32_t offset, float* out) {
    return read_float_at(mem, base, offset, &out[0]) && read_float_at(mem, base, offset + 4, &out[1]) &&
           read_float_at(mem, base, offset + 8, &out[2]);
}

// True when the whole 4-byte word at `address` lies inside the image.
bool word_in_image(const ImageRange& image, uint32_t address) {
    return image.size >= 4 && address >= image.base && address - image.base <= image.size - 4;
}

uint32_t operand_value(const uint8_t* live, uint32_t offset) {
    return static_cast<uint32_t>(live[offset]) | (static_cast<uint32_t>(live[offset + 1]) << 8) |
           (static_cast<uint32_t>(live[offset + 2]) << 16) | (static_cast<uint32_t>(live[offset + 3]) << 24);
}

InputRefusal from_lightmap(Refusal r) {
    switch (r) {
        case Refusal::None: return InputRefusal::None;
        case Refusal::VertexCount: return InputRefusal::VertexCount;
        case Refusal::CellSize: return InputRefusal::CellSize;
        case Refusal::HeightScale: return InputRefusal::HeightScale;
        case Refusal::Origin: return InputRefusal::Origin;
        case Refusal::Light: return InputRefusal::Light;
        case Refusal::SunDirection: return InputRefusal::SunDirection;
    }
    return InputRefusal::VertexCount;  // a reason added to the lightmap and not mapped here: refuse, never pass
}

}  // namespace

bool read_engine_word(const EngineMemory& mem, uint32_t address, uint32_t* out) {
    if (mem.view == nullptr || address == 0 || address + 4u < address) {
        return false;
    }
    const uint8_t* p = static_cast<const uint8_t*>(mem.view(mem.context, address, 4));
    if (p == nullptr) {
        return false;
    }
    *out = static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) | (static_cast<uint32_t>(p[2]) << 16) |
           (static_cast<uint32_t>(p[3]) << 24);
    return true;
}

const char* input_refusal_word(InputRefusal r) {
    switch (r) {
        case InputRefusal::None: return "none";
        case InputRefusal::NoWindow: return "no-window";
        case InputRefusal::WindowUnreadable: return "window-unreadable";
        case InputRefusal::WindowTooShort: return "window-too-short";
        case InputRefusal::OperandNotMasked: return "operand-not-masked";
        case InputRefusal::TerrainOperandOutsideImage: return "terrain-operand-outside-image";
        case InputRefusal::ScaleOperandOutsideImage: return "scale-operand-outside-image";
        case InputRefusal::OperandsEqual: return "operands-equal";
        case InputRefusal::GlobalUnreadable: return "global-unreadable";
        case InputRefusal::GraphicsNull: return "graphics-null";
        case InputRefusal::HolderUnreadable: return "holder-unreadable";
        case InputRefusal::HolderNull: return "holder-null";
        case InputRefusal::TerrainUnreadable: return "terrain-unreadable";
        case InputRefusal::TerrainNull: return "terrain-null";
        case InputRefusal::NodeUnreadable: return "node-unreadable";
        case InputRefusal::NodeNull: return "node-null";
        case InputRefusal::LightHolderUnreadable: return "light-holder-unreadable";
        case InputRefusal::LightHolderNull: return "light-holder-null";
        case InputRefusal::LightUnreadable: return "light-unreadable";
        case InputRefusal::LightNull: return "light-null";
        case InputRefusal::ScaleUnreadable: return "scale-unreadable";
        case InputRefusal::HeightsNull: return "heights-null";
        case InputRefusal::NormalCacheSet: return "normal-cache-set";
        case InputRefusal::VertexCount: return "vertex-count";
        case InputRefusal::CellSize: return "cell-size";
        case InputRefusal::HeightScale: return "height-scale";
        case InputRefusal::Origin: return "origin";
        case InputRefusal::Light: return "light";
        case InputRefusal::SunDirection: return "sun-direction";
        case InputRefusal::HeightsUnreadable: return "heights-unreadable";
    }
    return "unknown";
}

bool fill_operand_masked(const CivmlWindow& w, uint32_t offset) {
    if (w.mask == nullptr || w.length < offset + 4) {
        return false;
    }
    for (uint32_t k = 0; k < 4; ++k) {
        if (w.mask[offset + k] != 0) {
            return false;
        }
    }
    return true;
}

InputRefusal locate_globals(const EngineMemory& mem, const CivmlWindow& window, uint32_t window_address,
                            const ImageRange& image, Globals* out) {
    if (out == nullptr || window_address == 0 || mem.view == nullptr) {
        return InputRefusal::NoWindow;
    }
    // Both operands end by the later one's end (the terrain operand, at the higher offset).
    static_assert(kTerrainOperandOffset > kScaleOperandOffset, "the later operand decides the window length");
    if (window.mask == nullptr || window.length < kTerrainOperandOffset + 4) {
        return InputRefusal::WindowTooShort;
    }
    const uint8_t* live = static_cast<const uint8_t*>(mem.view(mem.context, window_address, window.length));
    if (live == nullptr) {
        return InputRefusal::WindowUnreadable;
    }
    if (!fill_operand_masked(window, kScaleOperandOffset) || !fill_operand_masked(window, kTerrainOperandOffset)) {
        return InputRefusal::OperandNotMasked;
    }
    const uint32_t terrain = operand_value(live, kTerrainOperandOffset);
    const uint32_t scale = operand_value(live, kScaleOperandOffset);
    if (!word_in_image(image, terrain)) {
        return InputRefusal::TerrainOperandOutsideImage;
    }
    if (!word_in_image(image, scale)) {
        return InputRefusal::ScaleOperandOutsideImage;
    }
    if (terrain == scale) {
        return InputRefusal::OperandsEqual;
    }
    out->terrain = terrain;
    out->scale = scale;
    return InputRefusal::None;
}

InputRefusal read_engine_inputs(const EngineMemory& mem, const Globals& globals, EngineInputs* out) {
    if (out == nullptr) {
        return InputRefusal::NoWindow;
    }
    // The pointer chain, each step either unreadable or null.
    uint32_t graphics = 0, holder = 0, terrain = 0, node = 0, light_holder = 0, light = 0;
    if (!read_engine_word(mem, globals.terrain, &graphics)) {
        return InputRefusal::GlobalUnreadable;
    }
    if (graphics == 0) {
        return InputRefusal::GraphicsNull;
    }
    if (!read32_at(mem, graphics, kHolderOffset, &holder)) {
        return InputRefusal::HolderUnreadable;
    }
    if (holder == 0) {
        return InputRefusal::HolderNull;
    }
    if (!read32_at(mem, holder, kTerrainOffset, &terrain)) {
        return InputRefusal::TerrainUnreadable;
    }
    if (terrain == 0) {
        return InputRefusal::TerrainNull;
    }
    EngineInputs fresh = {};
    uint32_t heights = 0, cache = 0;
    if (!read_float_at(mem, terrain, kCellX, &fresh.geometry.cell_x) ||
        !read_float_at(mem, terrain, kCellY, &fresh.geometry.cell_y) ||
        !read_float_at(mem, terrain, kHeightScale, &fresh.geometry.height_scale) ||
        !read32_at(mem, terrain, kVerticesA, &fresh.geometry.a) ||
        !read32_at(mem, terrain, kVerticesB, &fresh.geometry.b) || !read32_at(mem, terrain, kHeights, &heights) ||
        !read32_at(mem, terrain, kNormalCache, &cache)) {
        return InputRefusal::TerrainUnreadable;
    }
    if (!read32_at(mem, terrain, kNode, &node)) {
        return InputRefusal::NodeUnreadable;
    }
    if (node == 0) {
        return InputRefusal::NodeNull;
    }
    if (!read_float_at(mem, node, kOriginX, &fresh.geometry.origin_x) ||
        !read_float_at(mem, node, kOriginY, &fresh.geometry.origin_y)) {
        return InputRefusal::NodeUnreadable;
    }
    if (!read32_at(mem, graphics, kLightHolderOffset, &light_holder)) {
        return InputRefusal::LightHolderUnreadable;
    }
    if (light_holder == 0) {
        return InputRefusal::LightHolderNull;
    }
    if (!read_engine_word(mem, light_holder, &light)) {
        return InputRefusal::LightUnreadable;
    }
    if (light == 0) {
        return InputRefusal::LightNull;
    }
    if (!read_three(mem, light, kAmbient, fresh.light.ambient) ||
        !read_three(mem, light, kDiffuse, fresh.light.diffuse) ||
        !read_three(mem, light, kDirection, fresh.light.direction)) {
        return InputRefusal::LightUnreadable;
    }
    fresh.terrain_object = terrain;
    if (!read_engine_word(mem, globals.scale, &fresh.scale_bits)) {
        return InputRefusal::ScaleUnreadable;
    }
    if (heights == 0) {
        return InputRefusal::HeightsNull;
    }
    if (cache != 0) {
        return InputRefusal::NormalCacheSet;
    }
    const InputRefusal bad = from_lightmap(check_inputs(fresh.geometry, fresh.light));
    if (bad != InputRefusal::None) {
        return bad;
    }
    // The counts are now 2 to 8192 each, so the product is below 2^27.
    const uint8_t* bytes = static_cast<const uint8_t*>(
        mem.view(mem.context, heights, fresh.geometry.a * fresh.geometry.b));
    if (bytes == nullptr) {
        return InputRefusal::HeightsUnreadable;
    }
    fresh.heights = bytes;
    *out = fresh;
    return InputRefusal::None;
}

}  // namespace minimap
}  // namespace civ4cef

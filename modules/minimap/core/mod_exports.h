// modules/minimap/core/mod_exports.h
//
// Purpose: the grid size of the map, read through the mod DLL's exported accessors (FIX-001 Decision item 2,
//          rank 1 of the loader's target ladder, HOOK-003): `CvGlobals::getInstance`, `CvGlobals::getMap`,
//          `CvMap::getGridWidth` and `CvMap::getGridHeight`, the same names the exe imports and the same
//          accessors its own create reads the grid through. The module only looks the four addresses up through
//          the HostApi (`export_find`, context C) and calls them, as the engine does; it patches nothing in the
//          mod DLL and reads no mod object's fields. Portable: the calling conventions are the SDK's macros
//          (civml_thiscall.h), empty on a host build, where the native tests supply their own functions.
// Authors: Matt Modene (@mattmodene)
//
// The four names are MSVC 7.1 decorated names, as the mod DLL exports them (C2C's published definition file
// lists them; the loader's S12 prototype resolved all of them in game, 2026-11-29). `getInstance` is a static
// member (cdecl, no arguments), the others are thiscall.

#ifndef CIV4CEF_MINIMAP_MOD_EXPORTS_H
#define CIV4CEF_MINIMAP_MOD_EXPORTS_H

#include <stdint.h>

#include "modules/minimap/core/takeover.h"
#include "vendor/loader/sdk/civml_sdk.h"
#include "vendor/loader/sdk/civml_thiscall.h"

namespace civ4cef {
namespace minimap {

struct ModExports {
    using InstanceFn = void* (CIVML_CDECL*)();
    using MapFn = void* (CIVML_THISCALL*)(void* globals);
    using GridFn = int (CIVML_THISCALL*)(const void* map);

    InstanceFn instance = nullptr;
    MapFn      map = nullptr;
    GridFn     width = nullptr;
    GridFn     height = nullptr;
    bool       resolved = false;

    // Looks the four names up in the mod DLL (context C, after the mod DLL is mapped). True: all four resolved
    // and the accessors are callable. False: the first name that did not resolve is named in `*missing`.
    bool resolve(CivmlModule* self, const CivmlHostApi* api, const char** missing);

    // The GridSource function: the map's width and height, or false when any accessor fails or answers below 1.
    // `context` is the ModExports.
    static bool grid_size(void* context, uint32_t* width, uint32_t* height);
};

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_MINIMAP_MOD_EXPORTS_H

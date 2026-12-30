// modules/minimap/core/mod_exports.cpp
//
// Purpose: implementation of mod_exports.h. Restricted subset: no library call, no platform header.
// Authors: Matt Modene (@mattmodene)

#include "modules/minimap/core/mod_exports.h"

namespace civ4cef {
namespace minimap {

namespace {

constexpr const char* kGetInstance = "?getInstance@CvGlobals@@SAAAV1@XZ";
constexpr const char* kGetMap = "?getMap@CvGlobals@@QAEAAVCvMap@@XZ";
constexpr const char* kGetGridWidth = "?getGridWidth@CvMap@@QBEHXZ";
constexpr const char* kGetGridHeight = "?getGridHeight@CvMap@@QBEHXZ";

void* find(CivmlModule* self, const CivmlHostApi* api, const char* name) {
    void* address = nullptr;
    if (api->export_find(self, CIVML_IMAGE_MOD_DLL, name, &address) != CIVML_OK) {
        return nullptr;
    }
    return address;
}

}  // namespace

bool ModExports::resolve(CivmlModule* self, const CivmlHostApi* api, const char** missing) {
    resolved = false;
    if (api == nullptr || !CIVML_HAS_FIELD(CivmlHostApi, api, export_find) || api->export_find == nullptr) {
        *missing = "export_find";
        return false;
    }
    void* a = find(self, api, kGetInstance);
    if (a == nullptr) {
        *missing = kGetInstance;
        return false;
    }
    void* b = find(self, api, kGetMap);
    if (b == nullptr) {
        *missing = kGetMap;
        return false;
    }
    void* c = find(self, api, kGetGridWidth);
    if (c == nullptr) {
        *missing = kGetGridWidth;
        return false;
    }
    void* d = find(self, api, kGetGridHeight);
    if (d == nullptr) {
        *missing = kGetGridHeight;
        return false;
    }
    instance = reinterpret_cast<InstanceFn>(a);
    map = reinterpret_cast<MapFn>(b);
    width = reinterpret_cast<GridFn>(c);
    height = reinterpret_cast<GridFn>(d);
    resolved = true;
    return true;
}

bool ModExports::grid_size(void* context, uint32_t* out_w, uint32_t* out_h) {
    const ModExports* x = static_cast<const ModExports*>(context);
    if (x == nullptr || !x->resolved) {
        return false;
    }
    void* globals = x->instance();
    if (globals == nullptr) {
        return false;
    }
    void* map = x->map(globals);
    if (map == nullptr) {
        return false;
    }
    const int w = x->width(map);
    const int h = x->height(map);
    if (w < 1 || h < 1) {
        return false;
    }
    *out_w = static_cast<uint32_t>(w);
    *out_h = static_cast<uint32_t>(h);
    return true;
}

}  // namespace minimap
}  // namespace civ4cef

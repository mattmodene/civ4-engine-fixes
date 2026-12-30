// tests/loader-hosted/map_slots.h
//
// Purpose: the exe's three CvMap calls, made through the exe's delay-import slots of the loader's synthetic exe
//          (civ4-mod-loader tests/native/host_fixture.h), for the latitude adapters' loader-hosted tests. The loader's map
//          watch (SDK ABI 1.3, `map_watch`) arms at `gamedll-ready` and, once the exe's delay-load helper has resolved a slot,
//          the next safe point puts the loader's own wrapper there: the wrapper runs the real export and hands the
//          classified event to every registered handler, the latitude library's included. The fixture's images must carry
//          the delay imports in this order (init, a filler, reset, a filler, setupGraphical: every slot of interest 8-byte
//          aligned on the 64-bit test host) and the fake mod DLL must export the three names at kExports[0..2].
//          map_settle() is what the exe's first calls do: resolve each slot to the export, then a safe point. Until then a
//          slot holds the exe's binding thunk, which is never called here.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_TESTS_LOADER_HOSTED_MAP_SLOTS_H
#define CIV4CEF_TESTS_LOADER_HOSTED_MAP_SLOTS_H

#include <stdint.h>

#include "host_fixture.h"

namespace map_slots {

constexpr uint32_t kInit = 0, kReset = 1, kSetup = 2;   // which of the three
constexpr uint32_t kSlotIndex[3] = {0, 2, 4};          // their delay-import slots
constexpr uint32_t kExportOf[3] = {0, 1, 2};           // their indices in the fake mod DLL's sorted export table

inline uintptr_t* exe_slot(uint32_t which) {
    return reinterpret_cast<uintptr_t*>(&hostfx::g_arena->exe.bytes[pebuild::kDelayIatRva + 4 * kSlotIndex[which]]);
}

inline uintptr_t thunk_addr() {
    return reinterpret_cast<uintptr_t>(&hostfx::g_arena->exe.bytes[hostfx::kThunkRva]);
}

// Before the host starts: each slot holds the exe's binding thunk (an unresolved delay import).
inline void map_unresolved() {
    for (uint32_t i = 0; i < 3; ++i) {
        *exe_slot(i) = thunk_addr();
    }
}

// The exe's delay-load helper resolves the three slots to the exports, and the next safe point adopts them for the watch
// (on a 64-bit test host the wrapper's address does not fit the shim's arm, so the safe point swaps the slot: the same end
// state as the arm's answer). Once per process: a slot already resolved is left alone.
inline void map_settle(civ4ml::Host* h) {
    if (*exe_slot(kInit) != thunk_addr()) {
        return;
    }
    for (uint32_t i = 0; i < 3; ++i) {
        *exe_slot(i) = hostfx::mod_export(kExportOf[i]);
    }
    civ4ml::host_safe_point(h);
}

// Whether the loader's wrapper sits in every slot (not the export, not the thunk).
inline bool map_wrapped() {
    for (uint32_t i = 0; i < 3; ++i) {
        if (*exe_slot(i) == thunk_addr() || *exe_slot(i) == hostfx::mod_export(kExportOf[i])) {
            return false;
        }
    }
    return true;
}

using DataFn = void (*)(void*, void*);
using VoidFn = void (*)(void*);
inline void* map_object() {
    return reinterpret_cast<void*>(0x1234);   // the exe's CvMap: never dereferenced (the export is a bare `ret`)
}

inline void call_init(void* init_data) {
    reinterpret_cast<DataFn>(*exe_slot(kInit))(map_object(), init_data);
}
inline void call_reset(void* init_data) {
    reinterpret_cast<DataFn>(*exe_slot(kReset))(map_object(), init_data);
}
inline void call_setup() {
    reinterpret_cast<VoidFn>(*exe_slot(kSetup))(map_object());
}

}  // namespace map_slots

#endif  // CIV4CEF_TESTS_LOADER_HOSTED_MAP_SLOTS_H

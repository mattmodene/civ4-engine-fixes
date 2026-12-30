// modules/minimap/engine_glue.cpp
//
// Purpose: the platform half of the minimap module (engine_glue.h). The one file of the module that includes a
//          platform header. Restricted subset: no library call beyond VirtualQuery, VirtualAlloc and
//          VirtualFree, no allocation of its own, no global constructor.
// Authors: Matt Modene (@mattmodene)

#include "modules/minimap/engine_glue.h"

#include <windows.h>

#include "vendor/loader/lib/fixkit/engine_call.h"
#include "vendor/loader/lib/fixkit/regcall.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace minimap {

namespace {

constexpr DWORD kReadable = PAGE_READONLY | PAGE_READWRITE | PAGE_WRITECOPY | PAGE_EXECUTE_READ |
                            PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY;
// Writable includes the copy-on-write protections: a section of a loaded image that no code has written yet is
// reported as copy-on-write, and a write to such a page is legal (the system gives the process a private copy,
// which is what the engine's own first write does). Refusing them would make a module that writes a global in
// the image's data refuse for no reason the engine would.
constexpr DWORD kWritable = PAGE_READWRITE | PAGE_WRITECOPY | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY;
constexpr DWORD kExecutable = PAGE_EXECUTE | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY;

// True when every page of [address, address + length) is committed, not a guard page and has one of the
// protections in `need`. A range is walked region by region, so a block that spans several is checked whole.
bool range_has(uint32_t address, uint32_t length, DWORD need) {
    if (length == 0 || address == 0 || static_cast<uint64_t>(address) + length > 0x100000000ull) {
        return false;
    }
    uint64_t at = address;
    const uint64_t end = static_cast<uint64_t>(address) + length;
    while (at < end) {
        MEMORY_BASIC_INFORMATION info = {};
        if (VirtualQuery(reinterpret_cast<LPCVOID>(static_cast<uintptr_t>(at)), &info, sizeof info) != sizeof info) {
            return false;
        }
        if (info.State != MEM_COMMIT || (info.Protect & (PAGE_GUARD | PAGE_NOACCESS)) != 0 ||
            (info.Protect & need) == 0) {
            return false;
        }
        const uint64_t region_end = static_cast<uint64_t>(reinterpret_cast<uintptr_t>(info.BaseAddress)) + info.RegionSize;
        if (region_end <= at) {
            return false;
        }
        at = region_end;
    }
    return true;
}

// The engine's routines of the direct create, by convention (read from the GOG exe; FIX-001 items 11 to 15). Engine
// pointers are the 32-bit words they are on i686.
using AllocFn = uint32_t (*)(uint32_t bytes);                                                  // cdecl
using CtorFn = uint32_t(CIVML_THISCALL*)(uint32_t self, uint32_t w, uint32_t h, uint32_t fmt, uint32_t levels,
                                         uint32_t faces);                                       // thiscall, ret 0x14
using ManagerFn = uint32_t (*)();                                                               // cdecl, no arguments
using FactoryFn = uint32_t(CIVML_FASTCALL*)(uint32_t prefs, uint32_t name, uint32_t manager, uint32_t pixels,
                                              uint32_t flags);                                  // ecx, edx, three words, ret 0xc
using KindOfFn = uint32_t(CIVML_THISCALL*)(uint32_t self, uint32_t descriptor);                 // thiscall, ret 4
using DestroyFn = void(CIVML_THISCALL*)(uint32_t self, uint32_t flag);                          // the first virtual function

struct BoundDirect {
    DirectAddrs addrs;
};
BoundDirect g_direct = {};

uint32_t word_at(uint32_t address) {
    return range_has(address, 4, kReadable) ? *reinterpret_cast<const uint32_t*>(static_cast<uintptr_t>(address)) : 0u;
}

uint32_t direct_alloc(void*, uint32_t bytes) {
    return reinterpret_cast<AllocFn>(static_cast<uintptr_t>(g_direct.addrs.alloc))(bytes);
}
uint32_t direct_construct(void*, uint32_t self, uint32_t w, uint32_t h) {
    return reinterpret_cast<CtorFn>(static_cast<uintptr_t>(g_direct.addrs.ctor))(self, w, h, g_direct.addrs.format, 1u, 1u);
}
uint32_t direct_manager(void*) {
    return reinterpret_cast<ManagerFn>(static_cast<uintptr_t>(g_direct.addrs.manager))();
}
uint32_t direct_make_texture(void*, uint32_t manager, uint32_t pixels) {
    return reinterpret_cast<FactoryFn>(static_cast<uintptr_t>(g_direct.addrs.factory))(0u, g_direct.addrs.name, manager,
                                                                                         pixels, 0u);
}
uint32_t direct_kind_of(void*, uint32_t object) {
    return reinterpret_cast<KindOfFn>(static_cast<uintptr_t>(g_direct.addrs.kind_of))(object, g_direct.addrs.desc);
}
void direct_destroy(void*, uint32_t object) {
    const uint32_t vtable = word_at(object);
    const uint32_t slot0 = vtable != 0 ? word_at(vtable) : 0u;
    if (slot0 != 0 && range_has(slot0, 1, kExecutable)) {
        reinterpret_cast<DestroyFn>(static_cast<uintptr_t>(slot0))(object, 1u);
    }
}
bool direct_reserve(void*, uint32_t bytes) {
    void* p = VirtualAlloc(nullptr, bytes, MEM_RESERVE, PAGE_NOACCESS);
    if (p == nullptr) {
        return false;
    }
    VirtualFree(p, 0, MEM_RELEASE);
    return true;
}

}  // namespace

bool glue_bind_direct(void*, const DirectAddrs& addrs, DirectCalls* out) {
    const uint32_t fns[5] = {addrs.alloc, addrs.ctor, addrs.manager, addrs.factory, addrs.kind_of};
    for (uint32_t f : fns) {
        if (!range_has(f, 1, kExecutable)) {
            return false;
        }
    }
    g_direct.addrs = addrs;
    *out = {nullptr,          &direct_alloc,   &direct_construct, &direct_manager,
            &direct_make_texture, &direct_kind_of, &direct_destroy,   &direct_reserve};
    return true;
}

#ifdef CIV4CEF_TEST_BUILD
namespace {
using SamplerFn = void(CIVML_STDCALL*)(uint32_t terrain, const float* pos, float* normal, uint32_t water);
using DeleteFn = void (*)(uint32_t block);
OracleAddrs g_oracle = {};

bool oracle_build(void*, uint32_t terrain) {
    RegisterSet in = {};
    in.edi = terrain;
    RegisterSet out = {};
    return call_with_registers(nullptr, g_oracle.builder, &in, nullptr, 0, false, &out);
}
bool oracle_sample(void*, uint32_t terrain, const float pos[3], float normal[3]) {
    reinterpret_cast<SamplerFn>(static_cast<uintptr_t>(g_oracle.sampler))(terrain, pos, normal, 0u);
    return true;
}
bool oracle_release(void*, uint32_t block) {
    reinterpret_cast<DeleteFn>(static_cast<uintptr_t>(g_oracle.deleter))(block);
    return true;
}
}  // namespace

bool glue_bind_oracle(void*, const OracleAddrs& addrs, OracleCalls* out) {
    const uint32_t fns[3] = {addrs.sampler, addrs.builder, addrs.deleter};
    for (uint32_t f : fns) {
        if (!range_has(f, 1, kExecutable)) {
            return false;
        }
    }
    g_oracle = addrs;
    *out = {nullptr, &oracle_build, &oracle_sample, &oracle_release};
    return true;
}
#endif

const void* glue_view(void*, uint32_t address, uint32_t length) {
    return range_has(address, length, kReadable) ? reinterpret_cast<const void*>(static_cast<uintptr_t>(address)) : nullptr;
}

void* glue_writable(void*, uint32_t address, uint32_t length) {
    return range_has(address, length, kWritable) ? reinterpret_cast<void*>(static_cast<uintptr_t>(address)) : nullptr;
}

bool glue_executable(void*, uint32_t address, uint32_t length) {
    return range_has(address, length, kExecutable);
}

uint32_t glue_protection(void*, uint32_t address) {
    MEMORY_BASIC_INFORMATION info = {};
    if (address == 0 || VirtualQuery(reinterpret_cast<LPCVOID>(static_cast<uintptr_t>(address)), &info, sizeof info) != sizeof info ||
        info.State != MEM_COMMIT) {
        return 0;
    }
    return info.Protect;
}

void* glue_alloc(void*, size_t bytes) {
    return VirtualAlloc(nullptr, bytes, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
}

void glue_release(void*, void* block, size_t) {
    VirtualFree(block, 0, MEM_RELEASE);
}

#ifdef CIV4CEF_TEST_BUILD
uint32_t glue_tick_ms() {
    return static_cast<uint32_t>(GetTickCount());
}

namespace {
LONGLONG g_timer_start = 0;
}  // namespace

void glue_timer_start() {
    LARGE_INTEGER now = {};
    g_timer_start = QueryPerformanceCounter(&now) ? now.QuadPart : 0;
}

uint32_t glue_timer_us() {
    LARGE_INTEGER now = {}, freq = {};
    if (g_timer_start == 0 || !QueryPerformanceCounter(&now) || !QueryPerformanceFrequency(&freq) || freq.QuadPart <= 0 ||
        now.QuadPart < g_timer_start) {
        return 0;
    }
    const LONGLONG ticks = now.QuadPart - g_timer_start;
    const LONGLONG whole = ticks / freq.QuadPart;                                   // seconds
    const LONGLONG rest = (ticks % freq.QuadPart) * 1000000 / freq.QuadPart;      // the microseconds of the last second
    const LONGLONG us = whole >= 4294 ? 4294967295LL : whole * 1000000 + rest;
    return us > 4294967295LL ? 4294967295u : static_cast<uint32_t>(us);
}
#endif

}  // namespace minimap
}  // namespace civ4cef

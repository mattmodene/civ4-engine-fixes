// lib/fixkit/engine_call.h
//
// Purpose: the typed way a module calls a function of the game engine's own code (not one it replaced): the
//          calling-convention function-pointer types, an executable-range check on the address before a pointer is
//          made from it, and the seam for a call that passes arguments in registers. Header only, no platform
//          header, no library call; a module hands the page query in, so the native tests give a fake one.
//          Shared by every fix that calls an engine function (CML-005 item 1: a fix-kit file, because more
//          than one fix needs it, or is expected to).
// Authors: Matt Modene (@mattmodene)
//
// What it holds:
//   - StdcallFn / ThiscallFn: the function-pointer types of the two conventions the engine's exported and
//     internal functions use (the macros CIVML_STDCALL, here, and CIVML_THISCALL, the loader SDK's helper). Both
//     expand to nothing off i686, so a native test compiles the same call sites.
//   - EngineCalls::resolve<Fn>(address): a typed pointer to the engine function at `address`, or null when the
//     address is 0 or the page query does not vouch for `length` executable bytes there. The ADDRESS MUST COME
//     FROM THE LOADER'S VERIFIED SITE (`site_verify` returns it, or the image base plus a window's rva after the
//     loader's own commit-time verification): a module never takes an address from anywhere else, and an address is
//     never computed from a game build's number. A readable page is not proof of code; this check only refuses
//     data and unmapped pages.
//   - RegisterSet / RegisterCallFn: a call to an engine function that takes arguments in registers (the
//     engine's cache builder takes its terrain object in edi, the texture wrap its buffer in eax, for example).
//     That cannot be written in C++ without assembly, so the module is given the call as a function it calls
//     through `EngineCalls::registers`. The real one is `call_with_registers` (lib/fixkit/regcall.h, an i686
//     assembly stub; tested under Wine by `make test-regcall-wine`); it is linked only by a module that names it
//     (a release build that needs no register call links none). A fake shim, supplied by a native test, records
//     what it was asked, and `registers` stays null where no shim is bound: `call_registers` then returns false
//     and the caller takes its fallback.
//   - A fastcall engine function (the texture factory: format preferences in ecx, the name in edx, the rest on the
//     stack, removed by the callee) needs no shim: CIVML_FASTCALL types it.

#ifndef CIVML_FIXKIT_ENGINE_CALL_H
#define CIVML_FIXKIT_ENGINE_CALL_H

#include <stddef.h>
#include <stdint.h>

#include "sdk/civml_thiscall.h"

// The engine's stdcall functions: arguments on the stack, removed by the callee. Outside i686 (the native tests)
// there is no such convention and the macro is empty.
#if defined(__i386__) || defined(_M_IX86)
#define CIVML_STDCALL __attribute__((stdcall))
#else
#define CIVML_STDCALL
#endif

// The engine's fastcall-shaped functions: the first two arguments in ecx and edx, the rest on the stack, removed
// by the callee (the same as the compiler's fastcall). Empty off i686.
#if defined(__i386__) || defined(_M_IX86)
#define CIVML_FASTCALL __attribute__((fastcall))
#else
#define CIVML_FASTCALL
#endif

namespace civml {

template <class R, class... A>
using StdcallFn = R(CIVML_STDCALL*)(A...);

// `self` is the object (ECX under the engine's thiscall).
template <class R, class... A>
using ThiscallFn = R(CIVML_THISCALL*)(void* self, A...);

// True when `length` bytes at `address` are committed and executable (the platform's page query).
using ExecutableFn = bool (*)(void* context, uint32_t address, uint32_t length);

// The registers a register-convention call loads before the call and reads after it. The stack arguments are not
// here: they are passed beside it.
struct RegisterSet {
    uint32_t eax, ecx, edx, ebx, esi, edi;
};

// Calls the function at `target` with `in` loaded into the registers and `stack_count` words pushed from `stack`
// (the first word is the last argument pushed, as in a normal call), returning true when the call was made.
// `out` receives the registers after the call (eax holds a returned value). `callee_pops` says whether the
// function removes its own stack arguments; the real shim restores its stack from its own frame either way, so a
// wrong answer here cannot unbalance the stack, but it is kept as the call's documentation and for a fake.
using RegisterCallFn = bool (*)(void* context, uint32_t target, const RegisterSet* in, const uint32_t* stack,
                                uint32_t stack_count, bool callee_pops, RegisterSet* out);

struct EngineCalls {
    ExecutableFn   executable;  // null: nothing can be called
    void*          context;
    RegisterCallFn registers;   // null until the shim exists (see above)
    void*          registers_context;

    // A typed pointer to the engine function at `address` (a verified one), or null.
    template <class Fn>
    Fn resolve(uint32_t address, uint32_t length = 1u) const {
        if (executable == nullptr || address == 0u || length == 0u || !executable(context, address, length)) {
            return nullptr;
        }
        return reinterpret_cast<Fn>(static_cast<uintptr_t>(address));
    }

    // A register-convention call; false when there is no shim or the address is not executable.
    bool call_registers(uint32_t target, const RegisterSet& in, const uint32_t* stack, uint32_t stack_count,
                        bool callee_pops, RegisterSet* out) const {
        if (registers == nullptr || executable == nullptr || target == 0u || !executable(context, target, 1u)) {
            return false;
        }
        return registers(registers_context, target, &in, stack, stack_count, callee_pops, out);
    }
};

}  // namespace civml

#endif  // CIVML_FIXKIT_ENGINE_CALL_H

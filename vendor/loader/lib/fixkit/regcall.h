// lib/fixkit/regcall.h
//
// Purpose: the register-convention call shim of engine_call.h: one call of an engine function that takes arguments
//          in registers (for example the terrain normal-cache builder, whose terrain object is in edi, or a function
//          that takes a buffer in eax) with a stack-argument list, the registers after it handed back. i686 only: an
//          assembly stub (regcall.cpp); on any other target it does nothing and returns false, so the portable
//          callers and the native tests use a fake.
// Authors: Matt Modene (@mattmodene)
//
// Contract: `target` is the engine function's address, from a verified site and already checked executable by
// EngineCalls::call_registers. `in` is loaded into eax, ecx, edx, ebx, esi and edi (ebp is never loaded);
// `stack_count` words from `stack` are pushed so that stack[0] ends nearest the return address (stack[0] is the
// first argument of a normal call). After the call `out` holds the six registers. The caller's own ebx, esi, edi
// and ebp are saved and restored whatever the callee does with them, the stack is restored from the shim's own
// frame (so the answer to `callee_pops` cannot unbalance it), and the x87, SSE and flag state is left as the callee
// leaves it: a call under the engine's control word runs under it. `context` is unused. Returns true when the call
// was made.

#ifndef CIVML_FIXKIT_REGCALL_H
#define CIVML_FIXKIT_REGCALL_H

#include <stdint.h>

#include "lib/fixkit/engine_call.h"

namespace civml {

bool call_with_registers(void* context, uint32_t target, const RegisterSet* in, const uint32_t* stack,
                         uint32_t stack_count, bool callee_pops, RegisterSet* out);

}  // namespace civml

#endif  // CIVML_FIXKIT_REGCALL_H

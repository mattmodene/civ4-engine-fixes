// lib/fixkit/regcall.cpp
//
// Purpose: the register-convention call shim (regcall.h). Restricted subset: no library call, no allocation, no
//          global constructor; the one assembly block is the stub, built only for i686.
// Authors: Matt Modene (@mattmodene)

#include "lib/fixkit/regcall.h"

#include <stddef.h>

namespace civml {

namespace {

// The frame the stub reads and writes. The offsets are written in the assembly below and held by the asserts.
struct RegFrame {
    uint32_t        target;
    RegisterSet     in;
    const uint32_t* stack;
    uint32_t        count;
    RegisterSet     out;
};

static_assert(sizeof(RegisterSet) == 24, "the stub's offsets assume six words");
static_assert(offsetof(RegFrame, target) == 0 && offsetof(RegFrame, in) == 4 && offsetof(RegFrame, stack) == 28 &&
                  offsetof(RegFrame, count) == 32 && offsetof(RegFrame, out) == 36,
              "the stub's offsets");

}  // namespace

#if defined(__i386__)

extern "C" void civml_regcall_stub(void* frame);

// cdecl (the caller removes the one argument). Frame, from ebp: +8 the argument, -4 ebx, -8 esi, -12 edi, -16 the
// target slot (read by the call, so the pushes below cannot move it). The stack words are pushed last to first so
// that word 0 is nearest the return address; every register is loaded from the frame with eax last, and the
// registers are stored back with the callee's eax saved on the stack while eax holds the frame.
__asm__(
    ".text\n"
    ".globl _civml_regcall_stub\n"
    "_civml_regcall_stub:\n"
    "    push %ebp\n"
    "    mov %esp, %ebp\n"
    "    push %ebx\n"
    "    push %esi\n"
    "    push %edi\n"
    "    push $0\n"
    "    mov 8(%ebp), %eax\n"
    "    mov 0(%eax), %ecx\n"
    "    mov %ecx, -16(%ebp)\n"
    "    mov 32(%eax), %ecx\n"
    "    mov 28(%eax), %edx\n"
    "1:\n"
    "    test %ecx, %ecx\n"
    "    jz 2f\n"
    "    push -4(%edx,%ecx,4)\n"
    "    dec %ecx\n"
    "    jmp 1b\n"
    "2:\n"
    "    mov 8(%ebp), %eax\n"
    "    mov 12(%eax), %edx\n"
    "    mov 16(%eax), %ebx\n"
    "    mov 20(%eax), %esi\n"
    "    mov 24(%eax), %edi\n"
    "    mov 8(%eax), %ecx\n"
    "    mov 4(%eax), %eax\n"
    "    call *-16(%ebp)\n"
    "    push %eax\n"
    "    mov 8(%ebp), %eax\n"
    "    mov %ecx, 40(%eax)\n"
    "    mov %edx, 44(%eax)\n"
    "    mov %ebx, 48(%eax)\n"
    "    mov %esi, 52(%eax)\n"
    "    mov %edi, 56(%eax)\n"
    "    pop %ecx\n"
    "    mov %ecx, 36(%eax)\n"
    "    lea -12(%ebp), %esp\n"
    "    pop %edi\n"
    "    pop %esi\n"
    "    pop %ebx\n"
    "    pop %ebp\n"
    "    ret\n");

bool call_with_registers(void*, uint32_t target, const RegisterSet* in, const uint32_t* stack, uint32_t stack_count,
                         bool, RegisterSet* out) {
    if (target == 0 || in == nullptr || out == nullptr || (stack == nullptr && stack_count != 0)) {
        return false;
    }
    RegFrame frame = {};
    frame.target = target;
    frame.in = *in;
    frame.stack = stack;
    frame.count = stack_count;
    civml_regcall_stub(&frame);
    *out = frame.out;
    return true;
}

#else

bool call_with_registers(void*, uint32_t, const RegisterSet*, const uint32_t*, uint32_t, bool, RegisterSet*) {
    return false;  // no register convention to call off i686: a caller takes its fallback
}

#endif

}  // namespace civml

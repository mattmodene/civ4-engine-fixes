// modules/pak-mapping/stub.cpp
//
// Purpose: see stub.h. On i686 Windows these are the real routines, in assembly because the contracts pass arguments in registers
//          (docs/pak-mapping-fix-design.md 1.1) and the stub must leave the caller's general registers and flags as it found them.
//          The x87 and SSE state is not saved, which is safe at this one call site and must be checked again if
//          the site changes (docs/pak-mapping-fix-design.md 3.4).
//          Elsewhere (the host builds
//          that read the module's descriptor) they are inert.
// Authors: Matt Modene (@mattmodene)

#include "modules/pak-mapping/stub.h"

#if defined(__i386__) && defined(_WIN32)

__asm__(
    ".text\n"
    ".p2align 4\n"
    ".globl _civ4cef_pakmap_stub\n"
    "_civ4cef_pakmap_stub:\n"
    "    pushfl\n"
    "    pushal\n"                 // EBP itself is not changed by the push: it is still the caller's
    "    cld\n"
    "    movl %esp, %ebx\n"        // EBX is restored by popal
    "    andl $-16, %esp\n"
    "    subl $12, %esp\n"
    "    pushl %ebp\n"             // ESP is now a multiple of 16
    "    call _civ4cef_pakmap_on_catalog_call\n"
    "    movl %ebx, %esp\n"
    "    popal\n"
    "    popfl\n"
    "    jmpl *_civ4cef_pakmap_target\n"

    ".p2align 4\n"
    ".globl _civ4cef_pakmap_section\n"
    "_civ4cef_pakmap_section:\n"
    "    pushl %ebp\n"
    "    pushl %ebx\n"
    "    pushl %esi\n"
    "    pushl %edi\n"             // the arguments are now at 20, 24 and 28 from ESP
    "    movl 20(%esp), %eax\n"
    "    movl 24(%esp), %ebx\n"
    "    movl 28(%esp), %edi\n"
    "    cld\n"
    "    calll *%eax\n"
    "    cld\n"
    "    movzbl %al, %eax\n"
    "    popl %edi\n"
    "    popl %esi\n"
    "    popl %ebx\n"
    "    popl %ebp\n"
    "    retl\n"

    ".p2align 4\n"
    ".globl _civ4cef_pakmap_key\n"
    "_civ4cef_pakmap_key:\n"
    "    pushl %ebp\n"
    "    pushl %ebx\n"
    "    pushl %esi\n"
    "    pushl %edi\n"             // the arguments are now at 20, 24, 28 and 32 from ESP
    "    movl 20(%esp), %eax\n"
    "    movl 24(%esp), %ebx\n"
    "    movl 28(%esp), %edi\n"
    "    pushl 32(%esp)\n"         // the callee pops this one
    "    cld\n"
    "    calll *%eax\n"
    "    cld\n"
    "    movzbl %al, %eax\n"
    "    popl %edi\n"
    "    popl %esi\n"
    "    popl %ebx\n"
    "    popl %ebp\n"
    "    retl\n");

#else

extern "C" {
void     civ4cef_pakmap_stub(void) {}
uint32_t civ4cef_pakmap_section(uint32_t, const char*, void*) { return 0; }
uint32_t civ4cef_pakmap_key(uint32_t, void*, const char*, int32_t*) { return 0; }
}

#endif

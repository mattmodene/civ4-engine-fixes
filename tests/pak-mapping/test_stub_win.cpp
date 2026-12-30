// tests/pak-mapping/test_stub_win.cpp
//
// Purpose: the pak-mapping module's assembly (modules/pak-mapping/stub.cpp) run as real 32-bit code under Wine
//          (`make test-pak-mapping-wine`). The stub: a fake caller sets every general register and the flags, pushes words and calls
//          it, and a fake target records what arrives: the registers, flags, stack pointer, stack words and return address must be the
//          caller's (so the transfer was a jump), and the C++ function between must be called with a 16-byte aligned stack, a clear
//          direction flag and the caller's EBP, whatever it then clobbers. The thunks: fake lookups with exactly the contract of
//          docs/pak-mapping-fix-design.md 1.1 record what they receive and clobber everything that contract does not establish as
//          preserved, and the thunk's own caller must find its registers and stack intact. A test program, not shipped: it may use
//          the C runtime. run-stub-test.sh also builds it against broken copies of stub.cpp, which it must fail.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "modules/pak-mapping/stub.h"

#if !defined(__i386__)
#error "a 32-bit test"
#endif

extern "C" {
// Register order everywhere: eax, ecx, edx, ebx, esi, edi, ebp, eflags.
uint32_t g_in[8];
uint32_t g_at[8];
uint32_t g_pad, g_saved_esp, g_esp_before, g_at_esp, g_at_return, g_at_stack[3];
uint32_t g_cpp_calls, g_cpp_esp, g_cpp_flags, g_cpp_app;
uint32_t g_args[4];
uint32_t g_ret, g_after[5], g_after_flags;   // ebx, esi, edi, ebp, esp
uint32_t g_seen_ebx, g_seen_edi, g_seen_stack, g_seen_flags, g_result, g_out_value;
uint32_t civ4cef_pakmap_target = 0;

void run_stub(void);
void fake_target(void);
void after_stub_call(void);
void probe_thunk(const void* thunk);
void fake_section(void);
void fake_key(void);
}

__asm__(
    ".text\n"
    ".globl _run_stub\n"
    "_run_stub:\n"
    "    pushl %ebp\n    pushl %ebx\n    pushl %esi\n    pushl %edi\n    pushfl\n"
    "    movl %esp, _g_saved_esp\n"
    "    andl $-16, %esp\n"
    "    subl _g_pad, %esp\n"
    "    pushl $0xC0DE0003\n    pushl $0xC0DE0002\n    pushl $0xC0DE0001\n"
    "    pushl _g_in+28\n    popfl\n"
    "    movl _g_in+0, %eax\n    movl _g_in+4, %ecx\n    movl _g_in+8, %edx\n    movl _g_in+12, %ebx\n"
    "    movl _g_in+16, %esi\n    movl _g_in+20, %edi\n    movl _g_in+24, %ebp\n"
    "    movl %esp, _g_esp_before\n"
    "    call _civ4cef_pakmap_stub\n"
    ".globl _after_stub_call\n"
    "_after_stub_call:\n"
    "    movl _g_saved_esp, %esp\n"
    "    popfl\n    popl %edi\n    popl %esi\n    popl %ebx\n    popl %ebp\n    ret\n"

    ".globl _fake_target\n"
    "_fake_target:\n"
    "    movl %eax, _g_at+0\n    movl %ecx, _g_at+4\n    movl %edx, _g_at+8\n    movl %ebx, _g_at+12\n"
    "    movl %esi, _g_at+16\n    movl %edi, _g_at+20\n    movl %ebp, _g_at+24\n    movl %esp, _g_at_esp\n"
    "    pushfl\n    popl _g_at+28\n"
    "    movl 0(%esp), %eax\n    movl %eax, _g_at_return\n"
    "    movl 4(%esp), %eax\n    movl %eax, _g_at_stack+0\n"
    "    movl 8(%esp), %eax\n    movl %eax, _g_at_stack+4\n"
    "    movl 12(%esp), %eax\n    movl %eax, _g_at_stack+8\n"
    "    ret\n"

    // The stub's C++ function, as a cdecl callee that uses all the freedom cdecl gives it.
    ".globl _civ4cef_pakmap_on_catalog_call\n"
    "_civ4cef_pakmap_on_catalog_call:\n"
    "    movl %esp, _g_cpp_esp\n"
    "    pushfl\n    popl _g_cpp_flags\n"
    "    movl 4(%esp), %eax\n    movl %eax, _g_cpp_app\n"
    "    incl _g_cpp_calls\n"
    "    movl $0xBAD0BAD1, %eax\n    movl $0xBAD0BAD2, %ecx\n    movl $0xBAD0BAD3, %edx\n"
    "    movl $0x7FFFFFFF, 4(%esp)\n"
    "    addl %eax, %ecx\n"
    "    ret\n"

    ".globl _probe_thunk\n"
    "_probe_thunk:\n"
    "    pushl %ebp\n    pushl %ebx\n    pushl %esi\n    pushl %edi\n"
    "    movl 20(%esp), %eax\n"
    "    movl %esp, _g_saved_esp\n"
    "    pushl _g_args+12\n    pushl _g_args+8\n    pushl _g_args+4\n    pushl _g_args+0\n"
    "    movl %esp, _g_esp_before\n"
    "    movl $0x5AFE0001, %ebx\n    movl $0x5AFE0002, %esi\n    movl $0x5AFE0003, %edi\n    movl $0x5AFE0004, %ebp\n"
    "    call *%eax\n"
    "    movl %eax, _g_ret\n"
    "    movl %ebx, _g_after+0\n    movl %esi, _g_after+4\n    movl %edi, _g_after+8\n    movl %ebp, _g_after+12\n"
    "    movl %esp, _g_after+16\n"
    "    pushfl\n    popl _g_after_flags\n"
    "    cld\n"
    "    movl _g_saved_esp, %esp\n"
    "    popl %edi\n    popl %esi\n    popl %ebx\n    popl %ebp\n    ret\n"

    // Section lookup: EBX, EDI in; EBX, EDI, ESI, EBP preserved; no stack argument; AL out.
    ".globl _fake_section\n"
    "_fake_section:\n"
    "    movl %ebx, _g_seen_ebx\n    movl %edi, _g_seen_edi\n"
    "    pushfl\n    popl _g_seen_flags\n"
    "    movl $0xBAD0BAD2, %ecx\n    movl $0xBAD0BAD3, %edx\n"
    "    movl $0xFFFFFF00, %eax\n    orl _g_result, %eax\n"
    "    std\n    stc\n"
    "    ret\n"

    // Key lookup: EBX, EDI in; one stack argument, popped here; AL out; no register established as preserved.
    ".globl _fake_key\n"
    "_fake_key:\n"
    "    movl %ebx, _g_seen_ebx\n    movl %edi, _g_seen_edi\n"
    "    pushfl\n    popl _g_seen_flags\n"
    "    movl 4(%esp), %eax\n    movl %eax, _g_seen_stack\n"
    "    movl _g_out_value, %ecx\n    movl %ecx, (%eax)\n"
    "    movl $0xBAD0BAD2, %ecx\n    movl $0xBAD0BAD3, %edx\n    movl $0xBAD0BAD4, %ebx\n"
    "    movl $0xBAD0BAD5, %esi\n    movl $0xBAD0BAD6, %edi\n    movl $0xBAD0BAD7, %ebp\n"
    "    movl $0xFFFFFF00, %eax\n    orl _g_result, %eax\n"
    "    std\n    stc\n"
    "    ret $4\n");

namespace {

int g_failures = 0;
void check(bool ok, const char* what) {
    if (!ok) {
        ++g_failures;
        printf("FAIL: %s\n", what);
    }
}
uint32_t address_of(const void* p) {
    return static_cast<uint32_t>(reinterpret_cast<uintptr_t>(p));
}

constexpr uint32_t kFlagBits = 0x0CD5u;   // CF PF AF ZF SF DF OF
constexpr uint32_t kDf = 0x400u;

void test_stub() {
    civ4cef_pakmap_target = address_of(reinterpret_cast<const void*>(&fake_target));
    const uint32_t flag_sets[] = {0x202u, 0x202u | kFlagBits, 0x202u | 0x0001u, 0x202u | kDf};
    uint32_t       runs = 0;
    for (uint32_t pad = 0; pad < 16; pad += 4) {
        for (uint32_t flags : flag_sets) {
            for (uint32_t i = 0; i < 7; ++i) {
                g_in[i] = 0x11111111u * (i + 1u) + pad;   // synthetic, different in every register
            }
            g_in[7] = flags;
            memset(g_at, 0, sizeof g_at);
            g_pad = pad;
            run_stub();
            ++runs;
            check(memcmp(g_at, g_in, 7 * sizeof(uint32_t)) == 0, "stub: every general register arrives unchanged");
            check((g_at[7] & kFlagBits) == (flags & kFlagBits), "stub: the flags arrive unchanged");
            check(g_at_esp == g_esp_before - 4u, "stub: the stack pointer is the caller's call's (a jump, not a call)");
            check(g_at_return == address_of(reinterpret_cast<const void*>(&after_stub_call)), "stub: the return address is the caller's");
            check(g_at_stack[0] == 0xC0DE0001u && g_at_stack[1] == 0xC0DE0002u && g_at_stack[2] == 0xC0DE0003u,
                  "stub: the stack's contents are unchanged");
            check(g_cpp_calls == runs, "stub: the function is called once");
            check((g_cpp_esp + 4u) % 16u == 0u, "stub: the call is made with a 16-byte aligned stack");
            check((g_cpp_flags & kDf) == 0u, "stub: the call is made with the direction flag clear");
            check(g_cpp_app == g_in[6],"stub: the function receives the caller's EBP");
        }
    }
}

void check_caller_intact(const char* what) {
    check(g_after[0] == 0x5AFE0001u && g_after[1] == 0x5AFE0002u && g_after[2] == 0x5AFE0003u && g_after[3] == 0x5AFE0004u, what);
    check(g_after[4] == g_esp_before, "thunk: the stack is balanced");
    check((g_after_flags & kDf) == 0u, "thunk: the direction flag is clear on return");
}

void test_section_thunk() {
    static char name[] = "CONFIG";
    static int  data = 0;
    for (uint32_t result = 0; result < 2; ++result) {
        g_result = result;
        g_args[0] = address_of(reinterpret_cast<const void*>(&fake_section));
        g_args[1] = address_of(name);
        g_args[2] = address_of(&data);
        g_args[3] = 0;
        g_seen_ebx = g_seen_edi = 0;
        probe_thunk(reinterpret_cast<const void*>(&civ4cef_pakmap_section));
        check(g_seen_ebx == address_of(name) && g_seen_edi == address_of(&data), "section thunk: EBX is the name, EDI the data");
        check((g_seen_flags & kDf) == 0u, "section thunk: the direction flag is clear at the call");
        check(g_ret == result, "section thunk: returns AL alone");
        check_caller_intact("section thunk: the caller's EBX, ESI, EDI and EBP survive");
    }
}

void test_key_thunk() {
    static char name[] = "DisablePAKMemoryMapping";
    static int  data = 0;
    for (uint32_t result = 0; result < 2; ++result) {
        int32_t out = 0;
        g_result = result;
        g_out_value = 0xFFFFFFFFu;
        g_args[0] = address_of(reinterpret_cast<const void*>(&fake_key));
        g_args[1] = address_of(&data);
        g_args[2] = address_of(name);
        g_args[3] = address_of(&out);
        g_seen_ebx = g_seen_edi = g_seen_stack = 0;
        probe_thunk(reinterpret_cast<const void*>(&civ4cef_pakmap_key));
        check(g_seen_ebx == address_of(&data) && g_seen_edi == address_of(name), "key thunk: EBX is the data, EDI the key");
        check(g_seen_stack == address_of(&out), "key thunk: the out pointer is the stack argument");
        check(out == -1, "key thunk: the value arrives");
        check((g_seen_flags & kDf) == 0u, "key thunk: the direction flag is clear at the call");
        check(g_ret == result, "key thunk: returns AL alone");
        check_caller_intact("key thunk: the caller's EBX, ESI, EDI and EBP survive a callee that overwrites them");
    }
}

}  // namespace

int main(int argc, char** argv) {
    setvbuf(stdout, nullptr, _IONBF, 0);
    const char* const part = argc > 1 ? argv[1] : "all";
    if (strcmp(part, "all") == 0 || strcmp(part, "stub") == 0) {
        test_stub();
    }
    if (strcmp(part, "all") == 0 || strcmp(part, "thunks") == 0) {
        test_section_thunk();
        test_key_thunk();
    }
    if (g_failures != 0) {
        printf("test_stub_win: %d failure(s)\n", g_failures);
        return 1;
    }
    puts("test_stub_win: all checks passed");
    return 0;
}

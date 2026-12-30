// tests/gates/static_ctor.cpp
//
// Purpose: the fixture of `check-no-ctors` (docs/coding-standard.md, rules 14 and 19).
//          With STATIC_CTOR_BAD defined, a namespace-scope object has a dynamic
//          initialiser: the compiler emits a constructor table section into the
//          object, the CRT-free link still succeeds and `check-imports` still passes
//          the DLL, but nothing ever runs the constructor. The gate must reject that
//          object. With STATIC_CTOR_CPU defined, the control below plus a
//          `__builtin_cpu_supports` call, whose data a never-run constructor in the
//          builtins library fills; the gate must reject that object too. With
//          neither, it is the clean control: the same global, but as a plain struct
//          with no constructor, constant-initialised (`constinit`) and filled by an
//          explicit call, as rule 14 requires. Never shipped.
// Authors: Matt Modene (@mattmodene)

#include <windows.h>

namespace {

#if defined(STATIC_CTOR_BAD)
// A constructor whose value is only known at run time (a system call), so the
// compiler cannot fold it into a constant and must emit a dynamic initialiser.
struct ProcessTag {
    unsigned long pid;
    ProcessTag() : pid(GetCurrentProcessId()) {}
};
ProcessTag g_tag;
#else
// Constant-initialised (no code runs at load), filled by an explicit call.
struct ProcessTag {
    unsigned long pid;
};
constinit ProcessTag g_tag{};
#endif

}  // namespace

extern "C" {

// The DLL entry point; the link names it explicitly (see mk/common.mk).
BOOL WINAPI DllMain(HINSTANCE, DWORD reason, LPVOID) {
#if !defined(STATIC_CTOR_BAD)
    if (reason == DLL_PROCESS_ATTACH) {
        g_tag.pid = GetCurrentProcessId();
    }
#else
    (void)reason;
#endif
    return TRUE;
}

// Exported so that --gc-sections keeps the object and its initialiser.
__declspec(dllexport) unsigned long Civ4StaticCtorPid(void) {
    return g_tag.pid;
}

#if defined(STATIC_CTOR_CPU)
// Always 0 in a CRT-free DLL: __cpu_model is never filled (rule 19).
__declspec(dllexport) int Civ4StaticCtorHasSse42(void) {
    return __builtin_cpu_supports("sse4.2");
}
#endif

}  // extern "C"

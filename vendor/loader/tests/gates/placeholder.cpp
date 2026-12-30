// tests/gates/placeholder.cpp
//
// Purpose: the trivial DLL that proves the CRT-free link and the build gates
//          (import allow-list, size budget). Not part of the product.
//          With no macro defined it imports only what the allow-list names.
//          The PLACEHOLDER_BAD_* variants exist so `make selftest-gates` can
//          prove the import gate really fails; they are never shipped. The
//          PLACEHOLDER_BAD_SPIKE_* variants do the same for check-no-spike: a spike
//          switch name as an ASCII string, as a wide string, and a Civml_Spike export.
// Authors: Matt Modene (@mattmodene)

#include <windows.h>

#if defined(PLACEHOLDER_BAD_UCRT)
#include <stdio.h>
#endif

extern "C" {

// The DLL entry point; the link names it explicitly (see mk/common.mk) because
// -nostdlib drops the runtime's own start-up code.
BOOL WINAPI DllMain(HINSTANCE, DWORD, LPVOID) {
    return TRUE;
}

__declspec(dllexport) unsigned long Civ4PlaceholderPid(void) {
#if defined(PLACEHOLDER_BAD_UCRT)
    // A C runtime function: the link adds an api-ms-win-crt-* import.
    return static_cast<unsigned long>(puts("x"));
#elif defined(PLACEHOLDER_BAD_KERNEL32)
    // A kernel32 function that is not on the allow-list.
    return GetCurrentProcessorNumber();
#else
    return GetCurrentProcessId();
#endif
}

#if defined(PLACEHOLDER_BAD_SPIKE_STRING)
// A spike-only switch name (docs/spike-runbook.md, "must not ship"), ASCII. Exported so that
// --gc-sections keeps it.
extern __declspec(dllexport) const char Civ4PlaceholderSwitch[] = "CIV4ML_BREAK_SIG";
#elif defined(PLACEHOLDER_BAD_SPIKE_WIDE)
// The same name as a UTF-16 string, as a wide-character environment lookup would carry it.
extern __declspec(dllexport) const char16_t Civ4PlaceholderSwitch[] = u"CIV4ML_BREAK_SIG";
#elif defined(PLACEHOLDER_BAD_SPIKE_EXPORT)
// A spike export name.
__declspec(dllexport) int Civml_SpikeProbe(void) {
    return 1;
}
#endif

}  // extern "C"

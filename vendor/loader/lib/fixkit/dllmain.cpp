// lib/fixkit/dllmain.cpp
//
// Purpose: the DLL entry point every module DLL names to the linker (`DLL_ENTRY` in the vendored
//          mk/common.mk, `_DllMain@12`). A module does nothing at load: the loader calls its exports
//          at a safe point, outside the loader lock, and no module code runs in process attach
//          (SDK-001 11.8, context A). So the entry point does nothing and reports success. It is the
//          one platform-header file of a module's DLL; the module's own sources include none.
//          Restricted subset.
// Authors: Matt Modene (@mattmodene)

#include <windows.h>

extern "C" BOOL WINAPI DllMain(HINSTANCE, DWORD, LPVOID) {
    return TRUE;
}

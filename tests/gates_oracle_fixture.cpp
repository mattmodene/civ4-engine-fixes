// tests/gates_oracle_fixture.cpp
//
// Purpose: the DLL fixture of the oracle gate's self-test (`make selftest-oracle-gate`): it calls the test-build
//          oracle (modules/minimap/core/oracle.cpp) so that, built with -DCIV4CEF_TEST_BUILD=1, the DLL holds the
//          oracle's code and log strings and the gate must fail it; built without, it holds neither and the gate
//          must pass it. Not part of the product and never in DLLS.
// Authors: Matt Modene (@mattmodene)

#include <windows.h>

#ifdef CIV4CEF_TEST_BUILD
#include "modules/minimap/core/oracle.h"
#endif

extern "C" {

BOOL WINAPI DllMain(HINSTANCE, DWORD, LPVOID) {
    return TRUE;
}

__declspec(dllexport) unsigned long Civ4OracleFixture(unsigned long w) {
#ifdef CIV4CEF_TEST_BUILD
    using namespace civ4cef::minimap;
    OracleReport r = {};
    char         line[128];
    format_oracle_report(r, 4, line, sizeof line);
    return static_cast<unsigned long>(line[0]) + oracle_walk_count(w, w, 3);
#else
    return w;
#endif
}

}

// tests/minimap/host_glue.cpp
//
// Purpose: the host-test definitions of the four platform operations of the minimap module
//          (modules/minimap/engine_glue.h), for the native test that links the module's exports: a host process
//          has no 32-bit engine address space, so nothing is writable and nothing is viewable unless the test says
//          what the view answers (host_glue.h), and the cache's block comes
//          from the host allocator. The takeover's behaviour against a fake engine is tested with a fake memory
//          (tests/minimap/test_takeover.cpp), not through these.
// Authors: Matt Modene (@mattmodene)

#include <stdlib.h>

#include "modules/minimap/engine_glue.h"
#include "tests/minimap/host_glue.h"

namespace hostglue {
const void* (*view)(uint32_t address, uint32_t length) = nullptr;
}  // namespace hostglue

namespace civ4cef {
namespace minimap {

const void* glue_view(void*, uint32_t address, uint32_t length) {
    return hostglue::view != nullptr ? hostglue::view(address, length) : nullptr;
}
void* glue_writable(void*, uint32_t, uint32_t) {
    return nullptr;
}
bool glue_executable(void*, uint32_t, uint32_t) {
    return false;
}
uint32_t glue_protection(void*, uint32_t) {
    return 0;
}
void* glue_alloc(void*, size_t bytes) {
    return calloc(1, bytes);
}
void glue_release(void*, void* block, size_t) {
    free(block);
}
bool glue_bind_direct(void*, const DirectAddrs&, DirectCalls*) {
    return false;  // the module-level tests never bind the direct create to a real engine
}

#ifdef CIV4CEF_TEST_BUILD
bool glue_bind_oracle(void*, const OracleAddrs&, OracleCalls*) {
    return false;
}
#endif

}  // namespace minimap
}  // namespace civ4cef

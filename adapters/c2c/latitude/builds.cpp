// adapters/c2c/latitude/builds.cpp
//
// Purpose: the C2C latitude adapter's read-build log context (builds.h). A build enters the list with its own coverage read
//          (FIX-002 item 3). Restricted subset.
// Authors: Matt Modene (@mattmodene)

#include "adapters/c2c/latitude/builds.h"
#include "lib/identity/identity.h"

namespace civ4cef {
namespace c2c_latitude {

namespace {

// A test build of the loader-hosted tests names its own read builds with -DC2C_LATITUDE_BUILDS_TABLE (a fixture: the
// release has no such define and the shipped values are the ones below).
#ifdef C2C_LATITUDE_BUILDS_TABLE
#include C2C_LATITUDE_BUILDS_TABLE
#else
// r11687 as the mod ships it (Release), CodeView GUID and age 1 [binary: r11687 DLL, the debug directory;
// docs/latitude-coverage-c2c.md]. A later build is not in the list until it has its own coverage read.
constexpr CivmlScopeIdentity kReadTable[] = {
    identity::from_text("54ACA6CD-5547-4BD9-B332-2C9C23D82EEC", 1),
};
#endif

}  // namespace

const uint32_t kReadBuildCount = sizeof kReadTable / sizeof kReadTable[0];
const CivmlScopeIdentity* const kReadBuilds = kReadTable;

bool is_read_build(const uint8_t guid[16], uint32_t age) {
    for (uint32_t i = 0; i < kReadBuildCount; ++i) {
        if (identity::same(kReadBuilds[i], guid, age)) {
            return true;
        }
    }
    return false;
}

}  // namespace c2c_latitude
}  // namespace civ4cef

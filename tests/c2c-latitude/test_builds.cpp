// tests/c2c-latitude/test_builds.cpp
//
// Purpose: the data of the C2C latitude adapter (adapters/c2c/latitude/builds.h): the read-build list (log context, never a gate) is
//          looked up by GUID and age together. There is no identity set or loader scope to test: the adapter declares none (FIX-002 item
//          3). The GUID-text reader is lib/identity's and is tested in tests/identity/.
// Authors: Matt Modene (@mattmodene)

#include "adapters/c2c/latitude/builds.h"
#include "lib/identity/identity.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef::c2c_latitude;

namespace {

void test_the_read_build_is_found_by_guid_and_age_together() {
    // The read build's identity is read from the same GUID text the table holds (the adapter's source is its only record of it,
    // CEF-003), so this checks the lookup, not the GUID digits. A build outside the list is not an error: it is `coverage=unread`.
    const CivmlScopeIdentity read = civ4cef::identity::from_text("54ACA6CD-5547-4BD9-B332-2C9C23D82EEC", 1);
    TK_CHECK_EQ(kReadBuildCount, 1u);
    TK_CHECK(is_read_build(read.guid, read.age));
    // GUID and age both: the PDB's age (2) is not the DLL's (1), and a GUID one digit apart is another build.
    TK_CHECK(!is_read_build(read.guid, 2));
    const CivmlScopeIdentity other = civ4cef::identity::from_text("54ACA6CD-5547-4BD9-B332-2C9C23D82EED", 1);
    TK_CHECK(!is_read_build(other.guid, other.age));
    const CivmlScopeIdentity r11689 = civ4cef::identity::from_text("BBA3A4C9-FCBA-48CB-ABB6-5949D7A2F74F", 1);   // the latest tested build, not yet read
    TK_CHECK(!is_read_build(r11689.guid, r11689.age));
}

}  // namespace

int main() {
    TK_RUN(test_the_read_build_is_found_by_guid_and_age_together);
    return tk_finish();
}

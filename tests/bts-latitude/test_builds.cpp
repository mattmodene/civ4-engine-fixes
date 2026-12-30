// tests/bts-latitude/test_builds.cpp
//
// Purpose: the identity data of the stock Beyond the Sword latitude adapter (adapters/bts/latitude/builds.h): the identity set the
//          descriptor hands the loader is made from the same entries, every entry has a row offset, and a lookup is by GUID and
//          age together. The stored bytes a lookup is given are made here by a different route from the code under test: the
//          text is parsed into the fields of the Windows GUID structure (a 32-bit, two 16-bit and eight 8-bit fields) and the
//          structure's bytes are taken as a little-endian host lays them out, which is what the CodeView record holds (the
//          text reader itself is lib/identity's, tested in tests/identity/). The last test is the cross-test of FIX-002's
//          acceptance on the identity data: no stock GUID is in the C2C adapter's read-build list (the C2C adapter has no identity
//          set since 2026-12-08, so the sets are no longer compared).
// Authors: Matt Modene (@mattmodene)

#include <stdio.h>
#include <string.h>

#include "adapters/bts/latitude/builds.h"
#include "adapters/c2c/latitude/builds.h"
#include "vendor/loader/tests/native/testkit.h"

namespace {

using namespace civ4cef::bts_latitude;

struct WinGuid {
    uint32_t d1;
    uint16_t d2;
    uint16_t d3;
    uint8_t  d4[8];
};
static_assert(sizeof(WinGuid) == 16, "the GUID structure has no padding");

// The stored bytes of a GUID text, by the structure route. False when the text is not a GUID.
bool stored_bytes(const char* text, uint8_t out[16]) {
    unsigned d1 = 0, d2 = 0, d3 = 0, b[8] = {};
    if (sscanf(text, "%8x-%4x-%4x-%2x%2x-%2x%2x%2x%2x%2x%2x", &d1, &d2, &d3, &b[0], &b[1], &b[2], &b[3], &b[4], &b[5], &b[6], &b[7]) != 11) {
        return false;
    }
    WinGuid g = {};
    g.d1 = d1;
    g.d2 = static_cast<uint16_t>(d2);
    g.d3 = static_cast<uint16_t>(d3);
    for (unsigned i = 0; i < 8; ++i) {
        g.d4[i] = static_cast<uint8_t>(b[i]);
    }
    memcpy(out, &g, 16);   // a little-endian host: the record's byte order
    return true;
}

void test_the_set_is_the_table() {
    TK_CHECK_EQ(kBuildCount, 2u);
    TK_CHECK_EQ(kScope.count, kBuildCount);
    TK_CHECK_EQ(kScope.struct_size, static_cast<uint32_t>(sizeof(CivmlModScope)));
    for (uint32_t i = 0; i < kBuildCount; ++i) {
        TK_CHECK(memcmp(kScope.identities[i].guid, kBuilds[i].id.guid, 16) == 0);
        TK_CHECK_EQ(kScope.identities[i].age, kBuilds[i].id.age);
        TK_CHECK(kBuilds[i].row_offset != 0u);   // a build without an offset is not supported
        TK_CHECK(kBuilds[i].sig_label[0] != '\0');
    }
}

// The two stock builds, each by the GUID the debug directory of its DLL holds (docs/latitude-stock-bts.md) and age 1.
void test_the_two_stock_builds_are_the_entries() {
    struct Want {
        const char* text;
        const char* label;
    };
    const Want wants[2] = {{"8263F97A-31C1-4907-BA88-7DF71FCA058B", "bts-gog-4a0c246c"},
                           {"B13880FE-CB0D-40D9-B9A2-647A1E077283", "bts-steam-53674f83"}};
    for (const Want& w : wants) {
        uint8_t guid[16];
        TK_CHECK(stored_bytes(w.text, guid));
        const Build* b = find_build(guid, 1);
        TK_CHECK(b != nullptr);
        if (b != nullptr) {
            TK_CHECK_EQ(b->row_offset, 6u);
            TK_CHECK(strcmp(b->sig_label, w.label) == 0);
        }
        // GUID and age together: another age is another build, and another GUID is another build.
        TK_CHECK(find_build(guid, 2) == nullptr);
        TK_CHECK(find_build(guid, 0) == nullptr);
        guid[15] ^= 1;
        TK_CHECK(find_build(guid, 1) == nullptr);
    }
}

// The C2C adapter has no identity set since 2026-12-08 (FIX-002 items 2, 3, 9 and 10: no GUID or age check limits its build; the mods it runs on are its `mods` list's),
// so the old disjoint-sets proof is gone. What remains of the cross-test is that no stock build is a build the C2C pair was read on:
// its `coverage=read` log line never claims a stock DLL, and no stock GUID is in its read list at any age.
void test_no_stock_identity_is_a_c2c_read_build() {
    for (uint32_t i = 0; i < kScope.count; ++i) {
        TK_CHECK(!civ4cef::c2c_latitude::is_read_build(kScope.identities[i].guid, kScope.identities[i].age));
        for (uint32_t k = 0; k < civ4cef::c2c_latitude::kReadBuildCount; ++k) {
            const CivmlScopeIdentity& other = civ4cef::c2c_latitude::kReadBuilds[k];
            TK_CHECK(memcmp(other.guid, kScope.identities[i].guid, 16) != 0);   // not even at another age
        }
    }
    for (uint32_t k = 0; k < civ4cef::c2c_latitude::kReadBuildCount; ++k) {
        const CivmlScopeIdentity& other = civ4cef::c2c_latitude::kReadBuilds[k];
        TK_CHECK(find_build(other.guid, other.age) == nullptr);
    }
}

}  // namespace

int main() {
    TK_RUN(test_the_set_is_the_table);
    TK_RUN(test_the_two_stock_builds_are_the_entries);
    TK_RUN(test_no_stock_identity_is_a_c2c_read_build);
    return tk_finish();
}

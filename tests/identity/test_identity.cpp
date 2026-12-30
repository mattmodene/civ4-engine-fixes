// tests/identity/test_identity.cpp
//
// Purpose: lib/identity (lib/identity/identity.h): the GUID text is read into the bytes the CodeView record stores, and an identity
//          is the same only when its age and all sixteen bytes are. The expected stored bytes are made here by a different route
//          from the code under test: the text is parsed into the fields of the Windows GUID structure (a 32-bit, two 16-bit and
//          eight 8-bit fields) and the structure's bytes are taken as a little-endian host lays them out, which is what the
//          CodeView record holds.
// Authors: Matt Modene (@mattmodene)

#include <stdio.h>
#include <string.h>

#include "lib/identity/identity.h"
#include "vendor/loader/tests/native/testkit.h"

namespace {

namespace identity = civ4cef::identity;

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

void test_text_to_stored_bytes() {
    constexpr CivmlScopeIdentity id = identity::from_text("12345678-9ABC-DEF0-0123-456789ABCDEF", 7);
    uint8_t want[16];
    TK_CHECK(stored_bytes("12345678-9ABC-DEF0-0123-456789ABCDEF", want));
    TK_CHECK(memcmp(id.guid, want, 16) == 0);
    TK_CHECK_EQ(id.age, 7u);
    constexpr CivmlScopeIdentity lower = identity::from_text("12345678-9abc-def0-0123-456789abcdef", 7);
    TK_CHECK(memcmp(lower.guid, want, 16) == 0);
    TK_CHECK_EQ(lower.age, 7u);
}

void test_same_needs_the_age_and_every_byte() {
    constexpr CivmlScopeIdentity id = identity::from_text("12345678-9ABC-DEF0-0123-456789ABCDEF", 7);
    uint8_t guid[16];
    TK_CHECK(stored_bytes("12345678-9ABC-DEF0-0123-456789ABCDEF", guid));
    TK_CHECK(identity::same(id, guid, 7));
    TK_CHECK(!identity::same(id, guid, 6));
    TK_CHECK(!identity::same(id, guid, 8));
    for (unsigned k = 0; k < 16; ++k) {
        guid[k] ^= 1;
        TK_CHECK(!identity::same(id, guid, 7));
        guid[k] ^= 1;
    }
    TK_CHECK(identity::same(id, guid, 7));   // every byte is back
}

}  // namespace

int main() {
    TK_RUN(test_text_to_stored_bytes);
    TK_RUN(test_same_needs_the_age_and_every_byte);
    return tk_finish();
}

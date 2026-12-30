// lib/identity/identity.h
//
// Purpose: the CodeView identity of a game DLL build (GUID and age) as the latitude adapters use it: a GUID written as text read at
//          compile time, and the compare of an identity with a loaded module's. It names no mod and no game build. Header only;
//          restricted subset.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_IDENTITY_IDENTITY_H
#define CIV4CEF_IDENTITY_IDENTITY_H

#include <stdint.h>

#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace identity {

// A GUID written as its usual text (8-4-4-4-12 hex digits with dashes), read at compile time into the bytes the
// CodeView record stores (the first three fields little-endian). The dashes keep it from being a byte run.
constexpr CivmlScopeIdentity from_text(const char* t, uint32_t age) {
    constexpr unsigned kStored[16] = {3, 2, 1, 0, 5, 4, 7, 6, 8, 9, 10, 11, 12, 13, 14, 15};
    CivmlScopeIdentity r = {};
    unsigned n = 0;
    for (unsigned i = 0; t[i] != '\0' && n < 16; ++i) {
        if (t[i] == '-') {
            continue;
        }
        const char hi = t[i];
        const char lo = t[i + 1];
        const unsigned h = hi >= 'A' ? static_cast<unsigned>((hi | 0x20) - 'a' + 10) : static_cast<unsigned>(hi - '0');
        const unsigned l = lo >= 'A' ? static_cast<unsigned>((lo | 0x20) - 'a' + 10) : static_cast<unsigned>(lo - '0');
        r.guid[kStored[n]] = static_cast<uint8_t>((h << 4) | l);
        ++n;
        ++i;
    }
    r.age = age;
    return r;
}

// True when the age and all 16 GUID bytes (as stored) are those of `id`.
inline bool same(const CivmlScopeIdentity& id, const uint8_t guid[16], uint32_t age) {
    bool equal = id.age == age;
    for (unsigned k = 0; k < 16 && equal; ++k) {
        equal = id.guid[k] == guid[k];
    }
    return equal;
}

}  // namespace identity
}  // namespace civ4cef

#endif  // CIV4CEF_IDENTITY_IDENTITY_H

// adapters/bts/latitude/builds.cpp
//
// Purpose: the builds the stock Beyond the Sword latitude adapter supports (builds.h). Each build is its own read
//          (FIX-002 item 3): a new build is a new entry only after its coverage read and its row offset. Restricted
//          subset.
// Authors: Matt Modene (@mattmodene)

#include "adapters/bts/latitude/builds.h"
#include "lib/identity/identity.h"

namespace civ4cef {
namespace bts_latitude {

namespace {

#include "adapters/bts/latitude/builds_table.inc"

constexpr uint32_t kCount = sizeof kTable / sizeof kTable[0];

struct Identities {
    CivmlScopeIdentity id[kCount];
};

constexpr Identities make_identities() {
    Identities r = {};
    for (uint32_t i = 0; i < kCount; ++i) {
        r.id[i] = kTable[i].id;
    }
    return r;
}

constexpr bool every_build_has_an_offset() {
    for (uint32_t i = 0; i < kCount; ++i) {
        if (kTable[i].row_offset == 0 || kTable[i].sig_label[0] == '\0') {
            return false;
        }
    }
    return true;
}
static_assert(every_build_has_an_offset(), "a build without a row offset is not supported");

constexpr Identities kIdentities = make_identities();

}  // namespace

static_assert(kCount == 2, "add a line to kBuilds for each table entry");
const Build kBuilds[kCount] = {kTable[0], kTable[1]};
const uint32_t kBuildCount = kCount;
const CivmlModScope kScope = {sizeof(CivmlModScope), kCount, kIdentities.id};

const Build* find_build(const uint8_t guid[16], uint32_t age) {
    for (uint32_t i = 0; i < kBuildCount; ++i) {
        if (identity::same(kBuilds[i].id, guid, age)) {
            return &kBuilds[i];
        }
    }
    return nullptr;
}

}  // namespace bts_latitude
}  // namespace civ4cef

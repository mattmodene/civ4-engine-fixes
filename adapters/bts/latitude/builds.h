// adapters/bts/latitude/builds.h
//
// Purpose: the stock Beyond the Sword latitude adapter's builds (CEF-003 item 2, FIX-002 item 2): one table, from which
//          the identity set the descriptor hands the loader is made. An entry is a build of the unmodded game DLL the
//          adapter supports: its CodeView GUID and age, the label of its hashed window directory (`dll-<label>` under
//          signatures/), and the byte offset of the plot's row field. A build with no row offset is not supported: the
//          adapter reads the row there and nowhere else. Restricted subset.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_ADAPTERS_BTS_LATITUDE_BUILDS_H
#define CIV4CEF_ADAPTERS_BTS_LATITUDE_BUILDS_H

#include <stdint.h>

#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace bts_latitude {

struct Build {
    CivmlScopeIdentity id;
    const char*        sig_label;   // the label of the signatures/dll-<label>/ windows, as vendor/loader/lib/sigtable keys them
    uint32_t           row_offset;  // bytes from the start of the plot object to its 16-bit row; never 0
};

// The same entries, as the descriptor's identity set (made from kBuilds at compile time, so the two cannot differ).
extern const Build kBuilds[];
extern const uint32_t kBuildCount;
extern const CivmlModScope kScope;

// The entry whose GUID bytes (as stored) and age are those, or null.
const Build* find_build(const uint8_t guid[16], uint32_t age);

}  // namespace bts_latitude
}  // namespace civ4cef

#endif  // CIV4CEF_ADAPTERS_BTS_LATITUDE_BUILDS_H

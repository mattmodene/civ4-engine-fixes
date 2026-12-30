// adapters/c2c/latitude/builds.h
//
// Purpose: the C2C latitude adapter's read-build log context (CEF-003 item 2, FIX-002 item 3). The adapter has NO identity set and no
//          build gate: its site and its row member come from the user's PDB map and the loader's verify (module.cpp). `kReadBuilds`
//          lists the builds whose own coverage read was made, for the log line `coverage=read|unread` only: it is never compared to
//          decide whether to run. Restricted subset.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_ADAPTERS_C2C_LATITUDE_BUILDS_H
#define CIV4CEF_ADAPTERS_C2C_LATITUDE_BUILDS_H

#include <stdint.h>

#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace c2c_latitude {

// The builds with their own coverage read (the log context): by CodeView GUID and age. Not a gate.
extern const CivmlScopeIdentity* const kReadBuilds;
extern const uint32_t kReadBuildCount;

// True when the GUID bytes (as stored) and age are a build with its own coverage read.
bool is_read_build(const uint8_t guid[16], uint32_t age);

}  // namespace c2c_latitude
}  // namespace civ4cef

#endif  // CIV4CEF_ADAPTERS_C2C_LATITUDE_BUILDS_H

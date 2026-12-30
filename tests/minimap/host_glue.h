// tests/minimap/host_glue.h
//
// Purpose: the one seam of the host-test platform operations (tests/minimap/host_glue.cpp): what the module's memory
//          view answers. A test that drives the module's exports past code-ready sets it, because the module locates
//          the engine's globals there from the bytes of the fill window.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_TESTS_MINIMAP_HOST_GLUE_H
#define CIV4CEF_TESTS_MINIMAP_HOST_GLUE_H

#include <stdint.h>

namespace hostglue {

// The bytes at a 32-bit engine address, or null. Null (the default): nothing is viewable.
extern const void* (*view)(uint32_t address, uint32_t length);

}  // namespace hostglue

#endif  // CIV4CEF_TESTS_MINIMAP_HOST_GLUE_H

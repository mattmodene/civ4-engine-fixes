// lib/fixkit/disable.h
//
// Purpose: the all-or-nothing self-disable of a module (CML-004; a fix-kit file,
//          CML-005 item 1). A module that finds it cannot do its whole job, because the build is not one it
//          knows, a signature does not match or a precondition fails, disables itself with ONE logged
//          reason and leaves the engine as it was. This is the one place that is written, so every
//          module words and reports it the same way. Restricted subset (no allocation, no library call).
// Authors: Matt Modene (@mattmodene)

#ifndef CIVML_FIXKIT_DISABLE_H
#define CIVML_FIXKIT_DISABLE_H

#include <stdint.h>

#include "sdk/civml_sdk.h"

namespace civml {

// Logs one WARN line, `disabling reason=<reason> detail=<detail>`, and asks the loader to disable the
// module (HostApi.request_disable: nothing is reverted inside the call; the loader reverts the module's
// hooks and calls module_shutdown at its next safe point). `reason` is a short lower-case token of a-z,
// 0-9 and '-' (the loader keeps 32 bytes of it and maps any other byte to '-'); `detail` is free text for
// the reader of the log and may be null. Returns the loader's status for the request, or
// CIVML_ERR_UNSUPPORTED when `api` is too short to hold request_disable (a core older than the v1.0
// table), in which case the caller returns a failure code from its entry point instead, which the loader
// also treats as a disable. The caller makes no other log line for the same event.
CivmlStatus self_disable(CivmlModule* self, const CivmlHostApi* api, const char* reason, const char* detail);

}  // namespace civml

#endif  // CIVML_FIXKIT_DISABLE_H

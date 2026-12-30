// lib/fixkit/disable.cpp
//
// Purpose: self_disable (lib/fixkit/disable.h). Restricted subset.
// Authors: Matt Modene (@mattmodene)

#include "lib/fixkit/disable.h"

#include "lib/fixkit/text.h"

namespace civml {

CivmlStatus self_disable(CivmlModule* self, const CivmlHostApi* api, const char* reason, const char* detail) {
    if (api == nullptr) {
        return CIVML_ERR_ARGUMENT;
    }
    if (CIVML_HAS_FIELD(CivmlHostApi, api, log) && api->log != nullptr) {
        Text<200> line;
        line.put("disabling reason=");
        line.put(reason);
        if (detail != nullptr) {
            line.put(" detail=");
            line.put(detail);
        }
        api->log(self, CIVML_LOG_WARN, line.c_str());
    }
    if (!CIVML_HAS_FIELD(CivmlHostApi, api, request_disable) || api->request_disable == nullptr) {
        return CIVML_ERR_UNSUPPORTED;
    }
    return api->request_disable(self, reason);
}

}  // namespace civml

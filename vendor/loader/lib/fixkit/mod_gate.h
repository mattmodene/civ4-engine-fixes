// lib/fixkit/mod_gate.h
//
// Purpose: the stand-down of a module that supports only some mods (SDK-001 item 11.8 `mod_folder`; SDK-004 item 4 "Who acts on
//          `requires` and `mods`"; CML-005 item 1). A module whose sidecar `mods` is not `any` reads the active mod from the host
//          and, when it is not one of the mods it supports, applies nothing and asks to be disabled with the reason
//          `mod-not-supported`: the manager's pre-launch warning can be overridden, a launch can be made outside the manager and the
//          game's own menu can change the mod, so each such module guards itself. This is the one place that is written, so every
//          module reads the report, matches the names and words the refusal the same way. Header-only; restricted subset (no
//          allocation, no library call).
//          THE RULE (fail closed): the module is supported only when the host's report is readable and names a listed mod. The
//          unmodded game is the word `base` (CIVML_MOD_BASE); a mod is its folder name, compared without regard to case
//          (CIVML_MOD_FOLDER); the explicit unknown (CIVML_MOD_UNKNOWN), a failed or refused call, a HostApi too short to hold
//          `mod_folder` and any kind the header does not define all read as not supported. A module that calls this requires ABI 1.1
//          (`abi_required`), so the loader refuses it before module_init on a core without `mod_folder`; the short-table case is the
//          second line of defence, not the contract.
// Authors: Matt Modene (@mattmodene)

#ifndef CIVML_FIXKIT_MOD_GATE_H
#define CIVML_FIXKIT_MOD_GATE_H

#include <stdint.h>

#include "lib/fixkit/disable.h"
#include "lib/fixkit/text.h"
#include "sdk/civml_sdk.h"

namespace civml {

// Equal ASCII text without regard to case (a folder name is compared that way; SDK-001 item 11.8). Both non-null.
inline bool mod_name_equal(const char* a, const char* b) {
    for (;; ++a, ++b) {
        char x = *a;
        char y = *b;
        if (x >= 'A' && x <= 'Z') {
            x = static_cast<char>(x - 'A' + 'a');
        }
        if (y >= 'A' && y <= 'Z') {
            y = static_cast<char>(y - 'A' + 'a');
        }
        if (x != y) {
            return false;
        }
        if (x == '\0') {
            return true;
        }
    }
}

// True when the active mod the host reports is one of `names` (`count` entries; `base` stands for the unmodded game). On false, `detail`
// (the worst line is 23 + 64 characters) says what was read, for the one log line of the refusal. Never throws, never writes through the host.
inline bool active_mod_listed(CivmlModule* self, const CivmlHostApi* api, const char* const* names, uint32_t count, LogText* detail) {
    if (api == nullptr || !CIVML_HAS_FIELD(CivmlHostApi, api, mod_folder) || api->mod_folder == nullptr) {
        detail->put("active-mod=unreadable (the host has no mod_folder)");
        return false;
    }
    uint32_t    kind = CIVML_MOD_UNKNOWN;
    const char* name = "";
    const CivmlStatus status = api->mod_folder(self, &kind, &name);
    if (status != CIVML_OK) {
        detail->put_u32("active-mod=unreadable status=", static_cast<uint32_t>(status));
        return false;
    }
    if (name == nullptr) {
        name = "";
    }
    if (kind == CIVML_MOD_BASE) {
        for (uint32_t i = 0; i < count; ++i) {
            if (mod_name_equal(names[i], "base")) {
                return true;
            }
        }
        detail->put("active-mod=base");
        return false;
    }
    if (kind == CIVML_MOD_FOLDER) {
        for (uint32_t i = 0; i < count; ++i) {
            if (!mod_name_equal(names[i], "base") && mod_name_equal(names[i], name)) {
                return true;
            }
        }
        detail->put("active-mod=folder name=");
        detail->put(name);
        return false;
    }
    detail->put(kind == CIVML_MOD_UNKNOWN ? "active-mod=unknown" : "active-mod=unreadable (a kind the SDK does not define)");
    return false;
}

// The stand-down. Returns true when the active mod is listed: the module goes on. Returns false when it is not: one WARN line
// `disabling reason=mod-not-supported detail=<what was read>` was logged and `request_disable` asked (the loader reverts nothing, there
// is nothing to revert, and logs its own disable line); `*status` is the loader's answer to the request, which the caller returns from
// module_init as for any other self-disable. The caller registers nothing before this call and nothing after a false.
inline bool mod_gate(CivmlModule* self, const CivmlHostApi* api, const char* const* names, uint32_t count, CivmlStatus* status) {
    LogText detail;   // the module-wide log text: one instantiation of put and put_u32 (a capacity of its own costs about 150 bytes in the DLL)
    if (active_mod_listed(self, api, names, count, &detail)) {
        *status = CIVML_OK;
        return true;
    }
    *status = self_disable(self, api, "mod-not-supported", detail.c_str());
    return false;
}

}  // namespace civml

#endif  // CIVML_FIXKIT_MOD_GATE_H

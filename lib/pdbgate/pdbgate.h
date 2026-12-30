// lib/pdbgate/pdbgate.h
//
// Purpose: the verified plan of a PDB-located adapter (CEF-003 items 2 and 5): bind a field through the user's
//          PDB map at the type the adapter declares, verify a PDB-symbol site's entry window before anything is registered, and stand
//          down with one reason when either fails. It names no mod and no symbol: the adapter passes both. Header-only; restricted subset
//          (no allocation, no library call). The module needs CIVML_NEEDS_PDB_MAP, is an adapter, and uses `field_info` (ABI 1.6; see kAbiRequired).
//          THE REASONS (CEF-003 item 5): `no-pdb-map` (no map selected for the mod DLL, one of another age included), `symbol-not-found`
//          (the map does not hold the requested name), `offset-miss` (the entry window does not verify at the symbol), `type-mismatch`
//          (a field's type is not the declared one); `field-info-absent`, `field-refused` and `site-refused` cover a refusal that is
//          none of those. Every stand-down line carries `notice=fix-not-applied`, the marker a reader of the log (civ4ml-manager) takes
//          to mean the fix was not applied; the loader writes it only for a scan-located site, so the module writes it here.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_PDBGATE_PDBGATE_H
#define CIV4CEF_PDBGATE_PDBGATE_H

#include <stdint.h>

#include "vendor/loader/lib/fixkit/disable.h"
#include "vendor/loader/lib/fixkit/text.h"
#include "vendor/loader/sdk/civml_field.h"
#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace pdbgate {

// The module ABI a PDB-located adapter declares: 1.6, the minor that appended `field_info` (SDK-001 11.2). The loader refuses such
// a module on an older core before module_init; bind_int_field still stands down with `field-info-absent` on a table without the
// function, so it is never called blind. Spelled out, not CIVML_ABI_VERSION.
constexpr uint32_t kAbiRequired = (CIVML_ABI_MAJOR << 16) | 6u;

// One WARN line, `disabling reason=<reason> detail=<name>[ status=<n>] notice=fix-not-applied`, and the request to be disabled. `name`
// is the requested symbol or `Class::member`: a name, never a number of the map. `status` is left out when 0. Returns the loader's
// answer, which module_init returns.
[[gnu::noinline]] inline CivmlStatus stand_down(CivmlModule* self, const CivmlHostApi* api, const char* reason, const char* name,
                                                CivmlStatus status = 0) {
    civml::LogText detail;
    detail.put(name);
    if (status != 0) {
        detail.put_u32(" status=", status);
    }
    detail.put(" notice=fix-not-applied");
    return civml::self_disable(self, api, reason, detail.c_str());
}

// Binds the integer field `name` (`Class::member`) with a width in `sizes` (CIVML_SIZE_*) and the signedness `sign` (CIVML_SIGN_*),
// judged by the SDK's own civml_type_accepts. True with `*out` filled. False when the module has stood down, `*stood_down` holding
// what module_init returns. A type that is not accepted is logged in the one stand-down line, not by the SDK's binder as well (its
// line writer costs a file step of the DLL). Contexts B and C.
inline bool bind_int_field(CivmlModule* self, const CivmlHostApi* api, const char* name, uint32_t sizes, uint32_t sign,
                           CivmlFieldInfo* out, CivmlStatus* stood_down) {
    CivmlFieldInfo info = {};
    info.struct_size = sizeof info;
    const bool offered = CIVML_HAS_FIELD(CivmlHostApi, api, field_info) && api->field_info != nullptr;
    const CivmlStatus st = offered ? api->field_info(self, name, &info) : CIVML_ERR_UNSUPPORTED;
    const char* reason = nullptr;
    CivmlStatus shown = 0;
    switch (st) {
        case CIVML_OK:
            if (civml_type_accepts(&info.type, CIVML_KIND_BIT(CIVML_TYPE_INT) | CIVML_KIND_BIT(CIVML_TYPE_ENUM), sizes, sign)) {
                *out = info;
                return true;
            }
            reason = "type-mismatch";
            break;
        case CIVML_ERR_NO_PDB_MAP:
        case CIVML_ERR_PDB_AGE:
            reason = "no-pdb-map";
            break;
        case CIVML_ERR_NOT_FOUND:
            reason = "symbol-not-found";
            break;
        case CIVML_ERR_UNSUPPORTED:
            reason = "field-info-absent";
            break;
        default:
            reason = "field-refused";
            shown = st;
            break;
    }
    *stood_down = stand_down(self, api, reason, name, shown);
    return false;
}

// Verifies a CIVML_SITE_PDB_SYMBOL site, read-only, before it is registered: the symbol is in the map and its entry window hashes at its
// address. True when it does. False when the module has stood down, `*stood_down` holding what module_init returns. Call it after
// the fields are bound, so that a missing map is already reported: a NOT_FOUND answer here then means the map lacks the symbol.
inline bool verify_site(CivmlModule* self, const CivmlHostApi* api, const CivmlSite* site, CivmlStatus* stood_down) {
    void* address = nullptr;
    const bool offered = CIVML_HAS_FIELD(CivmlHostApi, api, site_verify) && api->site_verify != nullptr;
    const CivmlStatus st = offered ? api->site_verify(self, site, &address) : CIVML_ERR_UNSUPPORTED;
    if (st == CIVML_OK) {
        return true;
    }
    const char* reason = st == CIVML_ERR_NOT_FOUND ? "symbol-not-found" : st == CIVML_ERR_MISMATCH ? "offset-miss" : "site-refused";
    const bool shown = st != CIVML_ERR_NOT_FOUND && st != CIVML_ERR_MISMATCH;
    *stood_down = stand_down(self, api, reason, site->symbol, shown ? st : 0);
    return false;
}

}  // namespace pdbgate
}  // namespace civ4cef

#endif  // CIV4CEF_PDBGATE_PDBGATE_H

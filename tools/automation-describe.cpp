// tools/automation-describe.cpp
//
// Purpose: a host command that prints the agent-automation module's descriptor as
//          `key=value` lines, from the module's own sources (modules/automation/module.cpp, linked in, not copied): the
//          descriptor the sidecar must agree with (SDK-004 item 9, CEF-004 item 5). `make check-automation-package` runs it
//          and `tools/check-automation-package.py` compares the lines with the staged sidecar. It reads the module's
//          constants through the real `module_describe`, so a drift is seen. The module has no options, so none are printed. Not part of any
//          DLL; hosted code (it uses the C library).
// Authors: Matt Modene (@mattmodene)

#include <stdio.h>

#include "vendor/loader/sdk/civml_sdk.h"

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);

namespace {

const char* target_word(uint32_t v) {
    return v == CIVML_TARGET_EXE ? "exe" : v == CIVML_TARGET_MOD_DLL ? "mod-dll" : v == CIVML_TARGET_BOTH ? "both" : "?";
}
const char* effect_word(uint32_t v) {
    return v == CIVML_EFFECT_PRESENTATION ? "presentation" : v == CIVML_EFFECT_GAMESTATE ? "gamestate" : "?";
}
const char* state_word(uint32_t v) {
    return v == CIVML_STATE_NONE ? "none" : v == CIVML_STATE_DERIVED ? "derived" : v == CIVML_STATE_SIDECAR ? "sidecar" : "?";
}

}  // namespace

int main() {
    const CivmlModuleDescriptor* d = module_describe();
    printf("name=%s\n", d->name);
    printf("version=%s\n", d->version);
    printf("abi_required=%u.%u\n", d->abi_required >> 16, d->abi_required & 0xFFFFu);
    printf("target_kind=%s\n", target_word(d->target_kind));
    printf("effect=%s\n", effect_word(d->effect));
    printf("state=%s\n", state_word(d->state));
    // the needs bits in bit order, as the sidecar writes them
    const char* names[5] = {"gamedll-mapped", "gamedll-ready", "pdb-map", "python-ready", "session-gate"};
    char needs[128] = "";
    unsigned used = 0;
    for (unsigned i = 0; i < 5; ++i) {
        if ((d->needs & (1u << i)) != 0) {
            used += static_cast<unsigned>(snprintf(needs + used, sizeof needs - used, "%s%s", used != 0 ? "," : "", names[i]));
        }
    }
    printf("needs=%s\n", used != 0 ? needs : "none");
    printf("mod_scope=%s\n", d->mod_scope == nullptr ? "any" : "identities");
    return 0;
}

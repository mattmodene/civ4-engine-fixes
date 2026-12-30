// tools/sidecar-describe.cpp
//
// Purpose: a kit file of role `gate` (CML-005 item 8c; generalised from civ4-engine-fixes' tools/sidecar-describe.cpp, the source of its
//          behaviour; mk/sidecars.mk builds it, one command per module). It includes tests/native/host_fixture.h of a loader checkout, which
//          is not a kit file (the host's sources are compiled in place from that checkout, never vendored), so a build puts
//          `$(LOADER_SRC)/tests/native` on its include path. A host command that prints one module's descriptor as the loader's own module host reads it back, as `key=value`
//          lines: it hands the module's four real exports (the module's own sources, linked in, not copied) to the loader's
//          `host_add_module`, compiled in place from a civ4-mod-loader checkout as `make test-loader-hosted` uses it, and prints
//          what the host recorded (name, version, target, effect, state, needs, the adapter identity set). The descriptor is
//          therefore read through the host's own describe fence, ABI and classification checks, and a module the host refuses is
//          refused here (exit 1). `make check-sidecars` compares the lines with each module's sidecar (CEF-004 part A item 5,
//          SDK-004 item 9). `abi_required` is the one field the host does not keep, so it is read from the same `module_describe`.
//          Not part of any DLL; hosted code (it uses the C library). Nothing is loaded from a built DLL file: the descriptor is the
//          module's source (CEF-004 item 5, "What this does not prove").
// Authors: Matt Modene (@mattmodene)
//
// Usage: sidecar-describe          (no arguments; one module is linked into each build of this file)
// Output: key=value lines on standard output, exit 0; `sidecar-describe: ...` on standard error and exit 1 when the host refuses the
//         module; the identity lines are `identity=<guid in 8-4-4-4-12 lower-case hex>:<age>` in the descriptor's order.

#include <stdio.h>
#include <string.h>

#include "host_fixture.h"

#ifndef SD_DLL_FILE
#error "SD_DLL_FILE (the module's DLL file name, <stem>.dll) is given by mk/sidecars.mk (`sd_module`)"
#endif

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);

// The module's signature lookup seam (vendor/loader/lib/sigtable): this command runs no module code beyond `module_describe`, so it finds nothing.
extern "C" const CivmlWindow* civml_sig_find(const char*, const char*) {
    return nullptr;
}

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
    civ4ml::Host* h = hostfx::fresh_host(nullptr);
    hostfx::reset_fakes();
    civ4ml::HostModuleExports e = {module_describe, module_init, module_on_phase, module_shutdown};
    if (civ4ml::host_add_module(h, e, SD_DLL_FILE) != CIVML_OK || h->count != 1u) {
        fprintf(stderr, "sidecar-describe: the loader's module host refused the module\n%s", hostfx::g_log);
        return 1;
    }
    const CivmlModule* m = &h->modules[0];
    const CivmlModuleDescriptor* d = module_describe();   // abi_required only: the host validates it and keeps no copy
    printf("name=%s\n", m->name);
    printf("version=%s\n", m->version);
    printf("abi_required=%u.%u\n", d->abi_required >> 16, d->abi_required & 0xFFFFu);
    printf("target_kind=%s\n", target_word(m->target_kind));
    printf("effect=%s\n", effect_word(m->effect));
    printf("state=%s\n", state_word(m->state_kind));
    const char* names[7] = {"gamedll-mapped", "gamedll-ready", "pdb-map", "python-ready", "session-gate", "mod-adapter",
                            "after-code-ready"};
    char needs[160] = "";
    unsigned used = 0;
    for (unsigned i = 0; i < 7; ++i) {
        if ((m->needs & (1u << i)) != 0) {
            const int wrote = snprintf(needs + used, sizeof needs - used, "%s%s", used != 0 ? "," : "", names[i]);
            if (wrote < 0) {
                break;
            }
            used += static_cast<unsigned>(wrote);
            if (used > sizeof needs - 1) {
                used = static_cast<unsigned>(sizeof needs - 1);   // truncated: clamp so the next `sizeof needs - used` never wraps
            }
        }
    }
    printf("needs=%s\n", used != 0 ? needs : "none");
    printf("mod_scope=%s\n", m->has_scope ? "identities" : "any");
    // The CodeView GUID is stored with its first three fields little-endian: text byte n is stored byte kStored[n].
    static const unsigned kStored[16] = {3, 2, 1, 0, 5, 4, 7, 6, 8, 9, 10, 11, 12, 13, 14, 15};
    for (uint32_t i = 0; m->has_scope && i < m->scope.count; ++i) {
        const CivmlScopeIdentity& id = m->scope.id[i];
        char text[40];
        unsigned n = 0;
        for (unsigned b = 0; b < 16; ++b) {
            if (b == 4 || b == 6 || b == 8 || b == 10) {
                text[n++] = '-';
            }
            n += static_cast<unsigned>(snprintf(text + n, sizeof text - n, "%02x", id.guid[kStored[b]]));
        }
        printf("identity=%s:%u\n", text, id.age);
    }
    return 0;
}

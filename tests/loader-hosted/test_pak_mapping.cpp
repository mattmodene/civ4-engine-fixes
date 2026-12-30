// tests/loader-hosted/test_pak_mapping.cpp
//
// Purpose: the pak-mapping module run THROUGH THE LOADER'S OWN MODULE HOST (civ4-mod-loader core/modhost.cpp: the real held start,
//          site_verify, data_claim, data_write, patch planner and claim table, over the synthetic exe of host_fixture.h). Only the
//          signature lookup and the two engine lookups are replaced. What is proved, for both build labels:
//          - a matching image gets one 4-byte patch, which points the call at the stub, and one data claim of the flag byte, and the
//            function the stub calls then writes the flag and puts the group back through the loader's data_write;
//          - an image the published windows do not match gets nothing;
//          - of two modules claiming the flag byte the second is refused and disabled; as the second, the module registers no patch;
//          - `not-reached` is logged when python-ready arrives and the patched call has not run.
//          Built only by `make test-loader-hosted` (mk/loader-hosted.mk), as its own binary: module exports have one set of names per
//          binary.
// Authors: Matt Modene (@mattmodene)

#include <stdio.h>
#include <string.h>

#include "host_fixture.h"
#include "modules/pak-mapping/core/pak_mapping.h"
#include "modules/pak-mapping/stub.h"
#include "vendor/loader/lib/sigtable/sigtable.h"

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);

namespace {

using namespace civ4ml;
using namespace hostfx;
namespace pak = civ4cef::pak_mapping;

// Seven windows of 0x40 bytes in the synthetic `.text`, in the order of the names; the flag byte in the exe's data.
constexpr uint32_t kCount = 7;
constexpr uint32_t kLen = 0x40u;
constexpr uint32_t kRva = 0x1100;
constexpr uint32_t kStep = 0x80;
constexpr uint32_t kTargetRva = 0x1800;
constexpr uint32_t kFlagRva = 0x2E00;
const char* const kNames[kCount] = {pak::kWindowCatalogCall,   pak::kWindowKeyRead,   pak::kWindowFlagStore, pak::kWindowFlagLoad,
                                    pak::kWindowSectionLookup, pak::kWindowKeyLookup, pak::kWindowMapGate};

struct PakWindow {
    uint8_t     mask[kLen];
    CivmlWindow w;
};
PakWindow g_windows[kCount];
bool      g_synthetic = true;   // false: the real compiled-in table, which cannot match the synthetic exe

uint8_t g_app[0x100];
uint8_t g_data[0x40];
constexpr uint32_t kGroupBefore = 0x11223344u;

}  // namespace

extern "C" const CivmlWindow* civml_sig_find(const char* label, const char* name) {
    if (label == nullptr || name == nullptr) {
        return nullptr;
    }
    if (g_synthetic) {
        for (uint32_t i = 0; i < kCount; ++i) {
            if (strcmp(name, kNames[i]) == 0) {
                return &g_windows[i].w;
            }
        }
        return nullptr;
    }
    for (const CivmlSigEntry* e = civml_sig_table; e->build_label != nullptr; ++e) {
        if (strcmp(e->build_label, label) == 0 && strcmp(e->name, name) == 0) {
            return &e->window;
        }
    }
    return nullptr;
}

// The stub and the engine's two lookups, in place of stub.cpp's assembly: the section lookup moves the current group, the key is 1.
extern "C" void civ4cef_pakmap_stub(void) {}
extern "C" uint32_t civ4cef_pakmap_section(uint32_t, const char*, void* data) {
    const uint32_t group = 0xCAFEu;
    memcpy(static_cast<uint8_t*>(data) + pak::kGroupOffset, &group, 4);
    return 1;
}
extern "C" uint32_t civ4cef_pakmap_key(uint32_t, void*, const char*, int32_t* out) {
    *out = 1;
    return 1;
}

namespace {

uint32_t exe_va(uint32_t rva) {
    return static_cast<uint32_t>(reinterpret_cast<uintptr_t>(g_arena->exe.bytes + rva));
}

void put32(uint32_t rva, uint32_t value) {
    memcpy(g_arena->exe.bytes + rva, &value, 4);
}

void prepare_exe() {
    for (uint32_t i = 0; i < kCount; ++i) {
        memset(g_arena->exe.bytes + kRva + i * kStep, static_cast<int>(0x90u + i), kLen);
    }
    const uint32_t call_field = kRva + pak::kCallFieldOffset;
    put32(call_field, kTargetRva - (call_field + 4u));
    put32(kRva + 2 * kStep + pak::kStoreFlagOffset, exe_va(kFlagRva));
    put32(kRva + 3 * kStep + pak::kLoadFlagOffset, exe_va(kFlagRva));
    g_arena->exe.bytes[kFlagRva] = 1;
    for (uint32_t i = 0; i < kCount; ++i) {
        PakWindow& p = g_windows[i];
        memset(p.mask, 0xFF, sizeof p.mask);
        if (i == 2) {
            memset(p.mask + pak::kStoreFlagOffset, 0, 4);
        }
        if (i == 3) {
            memset(p.mask + pak::kLoadFlagOffset, 0, 4);
        }
        p.w.mask = p.mask;
        p.w.length = kLen;
        p.w.rva = kRva + i * kStep;
        civml_sig_hash_masked(g_arena->exe.bytes + p.w.rva, p.mask, kLen, p.w.sha256);
    }
    memset(g_app, 0, sizeof g_app);
    uint8_t* data = g_data;
    memcpy(g_app + pak::kDataOffset, &data, sizeof data);
    memcpy(g_data + pak::kGroupOffset, &kGroupBefore, 4);
}

Host* fresh(const char* label, bool synthetic) {
    Host* h = fresh_host(nullptr);
    reset_fakes();
    prepare_exe();
    h->env.exe_build_label = label;
    g_synthetic = synthetic;
    return h;
}

HostModuleExports exports() {
    HostModuleExports e = {module_describe, module_init, module_on_phase, module_shutdown};
    return e;
}

void call_the_stubs_function() {
    civ4cef_pakmap_on_catalog_call(static_cast<uint32_t>(reinterpret_cast<uintptr_t>(g_app)));
}

uint32_t group() {
    uint32_t g = 0;
    memcpy(&g, g_data + pak::kGroupOffset, 4);
    return g;
}

const char* const kLabels[2] = {pak::kBuildLabelSteam, pak::kBuildLabelGog};

void test_a_matching_image_gets_one_patch_and_the_claim_and_the_writes_go_through_the_loader() {
    for (const char* label : kLabels) {
        Host* h = fresh(label, true);
        TK_CHECK_EQ(host_add_module(h, exports(), "pak-mapping.dll"), CIVML_OK);
        host_start(h);
        host_safe_point(h);
        const CivmlModule* m = host_module(h, "pak-mapping");
        if (m == nullptr || m->state != HostModState::Running) {
            fprintf(stderr, "  log:\n%s", g_log);
        }
        TK_CHECK(m != nullptr && m->state == HostModState::Running);
        if (m == nullptr) {
            continue;
        }
        TK_CHECK(log_has("module=pak-mapping applied plan=exe items=1"));
        TK_CHECK_EQ(log_count("module=pak-mapping data-claim image=exe length=1"), 1u);
        TK_CHECK_EQ(claims_count(&h->claims, m->owner), size_t{2});   // the call's displacement and the flag byte
        uint32_t displacement = 0;
        memcpy(&displacement, g_arena->exe.bytes + kRva + pak::kCallFieldOffset, 4);
        TK_CHECK_EQ(static_cast<uint32_t>(exe_va(kRva + pak::kCallFieldOffset) + 4u + displacement),
                    static_cast<uint32_t>(reinterpret_cast<uintptr_t>(&civ4cef_pakmap_stub)));
        TK_CHECK_EQ(civ4cef_pakmap_target, exe_va(kTargetRva));

        call_the_stubs_function();
        TK_CHECK_EQ(g_arena->exe.bytes[kFlagRva], 0);
        TK_CHECK_EQ(group(), kGroupBefore);
        TK_CHECK(log_has("wrote=0 reason=ini-disables group=restored"));
        host_python_ready(h);
        TK_CHECK(!log_has("not-reached"));
    }
}

void test_an_image_the_published_windows_do_not_match_gets_nothing() {
    for (const char* label : kLabels) {
        Host* h = fresh(label, false);
        uint8_t before[pebuild::kImageSize];
        memcpy(before, g_arena->exe.bytes, sizeof before);
        TK_CHECK_EQ(host_add_module(h, exports(), "pak-mapping.dll"), CIVML_OK);
        host_start(h);
        host_safe_point(h);
        const CivmlModule* m = host_module(h, "pak-mapping");
        TK_CHECK(m != nullptr);
        if (m == nullptr) {
            continue;
        }
        TK_CHECK(log_has("not armed: reason=window-failed"));
        TK_CHECK(!log_has("applied plan=exe"));
        TK_CHECK_EQ(claims_count(&h->claims, m->owner), size_t{0});
        TK_CHECK(memcmp(before, g_arena->exe.bytes, sizeof before) == 0);
    }
}

void test_not_reached_is_logged_at_python_ready() {
    Host* h = fresh(pak::kBuildLabelSteam, true);
    TK_CHECK_EQ(host_add_module(h, exports(), "pak-mapping.dll"), CIVML_OK);
    host_start(h);
    host_safe_point(h);
    host_python_ready(h);
    TK_CHECK_EQ(log_count("not-reached"), 1u);
}

// ---- A second claimant of the flag byte ----

CivmlStatus g_rival_status = CIVML_ERR_MODULE;
const CivmlModuleDescriptor* CIVML_CDECL rival_describe() {
    return &g_fake[1].spec.desc;
}
CivmlStatus CIVML_CDECL rival_init(CivmlModule* self, const CivmlHostApi* api) {
    g_rival_status = api->data_claim(self, g_arena->exe.bytes + kFlagRva, 1);
    return CIVML_OK;
}
CivmlStatus CIVML_CDECL rival_on_phase(CivmlModule*, const CivmlPhaseInfo*) { return CIVML_OK; }
void CIVML_CDECL rival_shutdown(CivmlModule*) {}

// The rival is held until code-ready as the module is, so the order of adding is the order of claiming.
void test_of_two_claimants_the_second_is_refused() {
    for (const char* label : kLabels) {
        for (int module_first = 0; module_first < 2; ++module_first) {
            Host* h = fresh(label, true);
            fake(1, "rival");
            g_fake[1].spec.desc.needs = CIVML_NEEDS_AFTER_CODE_READY;
            g_rival_status = CIVML_ERR_MODULE;
            const HostModuleExports rival = {rival_describe, rival_init, rival_on_phase, rival_shutdown};
            if (module_first != 0) {
                TK_CHECK_EQ(host_add_module(h, exports(), "pak-mapping.dll"), CIVML_OK);
                TK_CHECK_EQ(host_add_module(h, rival, "rival.dll"), CIVML_OK);
            } else {
                TK_CHECK_EQ(host_add_module(h, rival, "rival.dll"), CIVML_OK);
                TK_CHECK_EQ(host_add_module(h, exports(), "pak-mapping.dll"), CIVML_OK);
            }
            host_start(h);
            host_safe_point(h);
            host_safe_point(h);
            const CivmlModule* m = host_module(h, "pak-mapping");
            const CivmlModule* r = host_module(h, "rival");
            TK_CHECK(m != nullptr && r != nullptr);
            if (m == nullptr || r == nullptr) {
                continue;
            }
            TK_CHECK_EQ(log_count("claim-conflict"), 1u);
            if (module_first != 0) {
                TK_CHECK(m->state == HostModState::Running);
                TK_CHECK(r->state == HostModState::Disabled);
                TK_CHECK_EQ(g_rival_status, CIVML_ERR_CONFLICT);
            } else {
                TK_CHECK(r->state == HostModState::Running);
                TK_CHECK(m->state == HostModState::Disabled);
                TK_CHECK_EQ(g_rival_status, CIVML_OK);
                TK_CHECK(log_has("not armed: reason=claim-refused status="));
                TK_CHECK(!log_has("applied plan=exe"));
            }
        }
    }
}

}  // namespace

int main() {
    TK_RUN(test_a_matching_image_gets_one_patch_and_the_claim_and_the_writes_go_through_the_loader);
    TK_RUN(test_an_image_the_published_windows_do_not_match_gets_nothing);
    TK_RUN(test_not_reached_is_logged_at_python_ready);
    TK_RUN(test_of_two_claimants_the_second_is_refused);
    return tk_finish();
}

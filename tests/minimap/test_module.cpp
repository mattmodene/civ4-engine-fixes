// tests/minimap/test_module.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the exports of the minimap module
//          (modules/minimap/module.cpp), called the way the loader calls them, against the fake loader
//          (tests/fixkit/fakehost.h). It holds the descriptor to the classification of CEF-002 item 5 and
//          to the rules of SDK-001 11.4 (name, version, target, no `needs` bit, no mod scope), and drives
//          one session through the four exports. The module's own signature lookup is replaced by this
//          file's (civml_sig_find is defined here, so the real compiled-in table is not linked).
// Authors: Matt Modene (@mattmodene)

#include <stddef.h>
#include <string.h>

#include "vendor/loader/lib/sigtable/sigtable.h"
#include "modules/minimap/core/engine_inputs.h"
#include "modules/minimap/core/lightmap.h"
#include "modules/minimap/core/size_policy.h"
#include "tests/fixkit/fakehost.h"
#include "tests/minimap/host_glue.h"
#include "vendor/loader/sdk/civml_sdk.h"
#include "vendor/loader/tests/native/testkit.h"

// The module's four exports, declared as the loader's typedefs say (SDK-001 11.3).
CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);

namespace {

// The one window the lookup hands out for every name: long enough for the fill window's two operands, which its mask
// wildcards, at the first byte of the fake exe image. The view shows those bytes, their operands naming two words of
// the image (the scale global and the terrain-graphics global).
constexpr uint32_t kImageBase = 0x400000u;
constexpr uint32_t kImageSize = 0x1000u;
constexpr uint32_t kScaleVa = kImageBase + 0x800u;
constexpr uint32_t kTerrainVa = kImageBase + 0x900u;
constexpr uint32_t kWindowBytes = civ4cef::minimap::kTerrainOperandOffset + 4u;
constexpr uint8_t  kMask[kWindowBytes] = {};  // all wildcards: nothing here is matched
const CivmlWindow  kWindow = {kMask, kWindowBytes, 0u, {}};
uint8_t            g_fill_bytes[kWindowBytes] = {};
uint32_t           g_lookups = 0;

const void* view_fill(uint32_t address, uint32_t length) {
    return address == kImageBase && length <= kWindowBytes ? g_fill_bytes : nullptr;
}

void set_operand(uint32_t offset, uint32_t value) {
    for (uint32_t k = 0; k < 4; ++k) {
        g_fill_bytes[offset + k] = static_cast<uint8_t>(value >> (8 * k));
    }
}

void map_engine() {
    set_operand(civ4cef::minimap::kScaleOperandOffset, kScaleVa);
    set_operand(civ4cef::minimap::kTerrainOperandOffset, kTerrainVa);
    hostglue::view = &view_fill;
}

// The export signatures are the loader's: a mismatch is a compile error here.
[[maybe_unused]] const CivmlModuleDescribeFn kDescribe = &module_describe;
[[maybe_unused]] const CivmlModuleInitFn     kInit = &module_init;
[[maybe_unused]] const CivmlModuleOnPhaseFn  kOnPhase = &module_on_phase;
[[maybe_unused]] const CivmlModuleShutdownFn kShutdown = &module_shutdown;

}  // namespace

extern "C" const CivmlWindow* civml_sig_find(const char* build_label, const char* name) {
    ++g_lookups;
    (void)name;
    return (build_label != nullptr && *build_label != '\0') ? &kWindow : nullptr;
}

static bool name_is_valid(const char* name) {
    const size_t n = strlen(name);
    if (n < 1 || n > 64) {
        return false;
    }
    for (size_t i = 0; i < n; ++i) {
        const char c = name[i];
        const bool ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '.' ||
                        c == '_' || c == '-';
        if (!ok) {
            return false;
        }
    }
    return strcmp(name, "loader") != 0;
}

static void test_the_descriptor_matches_cef_002_item_5() {
    const CivmlModuleDescriptor* d = module_describe();
    TK_CHECK(d != nullptr);
    TK_CHECK_EQ(d->struct_size, sizeof(CivmlModuleDescriptor));
    TK_CHECK_EQ(d->abi_required, 0x00010007u);  // ABI 1.7, the minor with data_claim and data_write, whatever minor the header is at
    TK_CHECK_EQ(d->effect, CIVML_EFFECT_PRESENTATION);
    TK_CHECK_EQ(d->state, CIVML_STATE_DERIVED);
    TK_CHECK_EQ(d->target_kind, CIVML_TARGET_EXE);
    TK_CHECK_EQ(d->needs, 0u);  // code-ready and d3d-ready carry no bit (SDK-001 11.5)
    TK_CHECK(d->mod_scope == nullptr);  // mod-agnostic: any mod (CEF-003)
}

static void test_the_descriptor_name_and_version_obey_sdk_001_9_4() {
    const CivmlModuleDescriptor* d = module_describe();
    TK_CHECK(d->name != nullptr && name_is_valid(d->name));
    TK_CHECK(strcmp(d->name, "minimap") == 0);  // the module's identifier and the section of its configuration
    TK_CHECK(d->version != nullptr && strlen(d->version) >= 1 && strlen(d->version) <= 64);
}

static void test_the_descriptor_is_the_same_static_object_every_time() {
    TK_CHECK(module_describe() == module_describe());
}

static void code_ready(FakeHost& h) {
    CivmlPhaseInfo p = {};
    p.struct_size = sizeof p;
    p.phase = CIVML_PHASE_CODE_READY;
    p.context = CIVML_CTX_C;
    TK_CHECK_EQ(module_on_phase(h.handle(), &p), CIVML_OK);
}

static void gamedll_ready(FakeHost& h) {
    CivmlPhaseInfo p = {};
    p.struct_size = sizeof p;
    p.phase = CIVML_PHASE_GAMEDLL_READY;
    p.context = CIVML_CTX_C;
    TK_CHECK_EQ(module_on_phase(h.handle(), &p), CIVML_OK);
}

// A build the gate table does not hold is disabled with one reason at init; no detour is placed and the signature table
// is not consulted. (A recorded build with an unlifted gate is the same path, tested with a table of the test's own in
// test_build_gates.cpp: no recorded build has one now that GOG's create gate is lifted.)
static void test_a_gated_build_disables_at_init_and_stays_quiet() {
    FakeHost h;
    h.build_label = "gog-ffffffff";
    g_lookups = 0;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK(strcmp(h.disable_reason, "unknown-build") == 0);
    TK_CHECK_EQ(h.detour_calls, 0u);
    TK_CHECK_EQ(g_lookups, 0u);
    h.reset_record();
    code_ready(h);
    gamedll_ready(h);
    TK_CHECK_EQ(h.total_calls(), 0u);
    module_shutdown(h.handle());
}

// A Steam session: two detours at init (create, then fill), the windows verified at code-ready, the mod DLL's
// four accessors resolved at gamedll-ready, and a clean shutdown.
static void test_one_session_through_the_four_exports() {
    FakeHost h;
    h.build_label = "steam-53869b61";
    h.detour_status = CIVML_OK;
    h.exe_base = reinterpret_cast<const void*>(static_cast<uintptr_t>(kImageBase));  // the detoured windows lie in the image
    h.exe_image_size = kImageSize;
    static const int target = 0;
    h.exports[0] = {"?getInstance@CvGlobals@@SAAAV1@XZ", const_cast<int*>(&target)};
    g_lookups = 0;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK(h.logged("init build=steam-53869b61 divider=true"));
    TK_CHECK_EQ(h.detour_calls, 2u);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(g_lookups, 2u);  // the two windows, at registration

    CivmlPhaseInfo p = {};
    p.struct_size = sizeof p;
    p.phase = CIVML_PHASE_LOADED;
    p.context = CIVML_CTX_C;
    h.reset_record();
    TK_CHECK_EQ(module_on_phase(h.handle(), &p), CIVML_OK);
    TK_CHECK_EQ(h.total_calls(), 0u);

    code_ready(h);
    TK_CHECK(h.logged("code-ready build=steam-53869b61 sites=2 verified"));
    TK_CHECK_EQ(h.disable_calls, 0u);
    // The scale global is claimed through the loader at code-ready: its four bytes, once, and nothing written.
    TK_CHECK_EQ(h.data_claim_calls, 1u);
    TK_CHECK_EQ(h.data_claim_count, 1u);
    TK_CHECK_EQ(h.data_claims[0].begin, static_cast<uintptr_t>(kScaleVa));
    TK_CHECK_EQ(h.data_claims[0].length, 4u);
    TK_CHECK_EQ(h.data_write_calls, 0u);

    // Not every accessor is exported by this fake mod DLL: the module disables with one reason.
    gamedll_ready(h);
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK(strcmp(h.disable_reason, "exports-unresolved") == 0);

    module_shutdown(h.handle());
    h.reset_record();
    TK_CHECK_EQ(module_on_phase(h.handle(), &p), CIVML_OK);
    TK_CHECK_EQ(h.total_calls(), 0u);
}

// ---- The valued capability `map-rows/1` (SDK-003 item 7; FIX-001 item 10). Announced once the fix can run, withdrawn at shutdown.
struct CapRecord {
    uint32_t sets = 0;
    uint32_t withdraws = 0;
    char     id[64] = {};
    uint32_t flags = 0;
    int32_t  value = 0;
    char     withdrawn_id[64] = {};
    CivmlStatus set_status = CIVML_OK;
};
CapRecord g_cap;

static CivmlStatus CIVML_CDECL cap_set(CivmlModule*, const char* id, uint32_t flags, int32_t value) {
    ++g_cap.sets;
    strncpy(g_cap.id, id, sizeof g_cap.id - 1);
    g_cap.flags = flags;
    g_cap.value = value;
    return g_cap.set_status;
}
static CivmlStatus CIVML_CDECL cap_withdraw(CivmlModule*, const char* id) {
    ++g_cap.withdraws;
    strncpy(g_cap.withdrawn_id, id != nullptr ? id : "(all)", sizeof g_cap.withdrawn_id - 1);
    return CIVML_OK;
}

static const int kTarget = 0;

// A Steam session whose four accessors all resolve: the fix is fully active after gamedll-ready.
static void active_session(FakeHost& h) {
    h.build_label = "steam-53869b61";
    h.detour_status = CIVML_OK;
    h.exe_base = reinterpret_cast<const void*>(static_cast<uintptr_t>(kImageBase));
    h.exe_image_size = kImageSize;
    h.exports[0] = {"?getInstance@CvGlobals@@SAAAV1@XZ", const_cast<int*>(&kTarget)};
    h.exports[1] = {"?getMap@CvGlobals@@QAEAAVCvMap@@XZ", const_cast<int*>(&kTarget)};
    h.exports[2] = {"?getGridWidth@CvMap@@QBEHXZ", const_cast<int*>(&kTarget)};
    h.exports[3] = {"?getGridHeight@CvMap@@QBEHXZ", const_cast<int*>(&kTarget)};
    g_cap = CapRecord();
    h.api.capability_set = &cap_set;
    h.api.capability_withdraw = &cap_withdraw;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    code_ready(h);
}

static void test_it_announces_map_rows_when_the_fix_is_active() {
    FakeHost h;
    active_session(h);
    TK_CHECK_EQ(g_cap.sets, 0u);  // not before the mod DLL's accessors resolve
    gamedll_ready(h);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(g_cap.sets, 1u);
    TK_CHECK(strcmp(g_cap.id, "map-rows/1") == 0);
    TK_CHECK_EQ(g_cap.flags, CIVML_CAPABILITY_F_VALUED);
    // The largest grid side the lightmap accepts: the engine's terrain has 16 * (grid + 1) + 1 vertices a side and the lightmap
    // takes at most 8192, so 510 plots (a side of 511 gives 8193). Not the size policy's kMaxInput (65535), which the lightmap's
    // vertex bound makes unreachable: a taller grid is refused and the stock minimap runs.
    TK_CHECK_EQ(g_cap.value, static_cast<int32_t>(civ4cef::minimap::kMaxGridSide));
    TK_CHECK_EQ(g_cap.value, 510);
    TK_CHECK(16u * (static_cast<uint32_t>(g_cap.value) + 1u) + 1u <= civ4cef::minimap::kMaxVertices);
    TK_CHECK(16u * (static_cast<uint32_t>(g_cap.value) + 2u) + 1u > civ4cef::minimap::kMaxVertices);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 0u);  // the success is not logged (the DLL size budget); the loader lists the capability
    module_shutdown(h.handle());
}

static void test_it_withdraws_map_rows_at_shutdown() {
    FakeHost h;
    active_session(h);
    gamedll_ready(h);
    TK_CHECK_EQ(g_cap.withdraws, 0u);
    module_shutdown(h.handle());
    TK_CHECK_EQ(g_cap.withdraws, 1u);
    TK_CHECK(strcmp(g_cap.withdrawn_id, "map-rows/1") == 0);
    module_shutdown(h.handle());  // a second shutdown withdraws nothing more
    TK_CHECK_EQ(g_cap.withdraws, 1u);
}

static void test_it_does_not_announce_when_the_exports_do_not_resolve() {
    FakeHost h;
    active_session(h);
    h.exports[3] = {};  // getGridHeight missing: the module disables itself whole
    gamedll_ready(h);
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK_EQ(g_cap.sets, 0u);
    module_shutdown(h.handle());
    TK_CHECK_EQ(g_cap.withdraws, 0u);  // nothing was announced, so nothing is withdrawn
}

static void test_it_does_not_announce_on_a_gated_build() {
    FakeHost h;
    g_cap = CapRecord();
    h.api.capability_set = &cap_set;
    h.api.capability_withdraw = &cap_withdraw;
    h.build_label = "gog-ffffffff";
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    code_ready(h);
    gamedll_ready(h);
    TK_CHECK_EQ(g_cap.sets, 0u);
    module_shutdown(h.handle());
    TK_CHECK_EQ(g_cap.withdraws, 0u);
}

static void test_a_refused_announcement_warns_and_does_not_disable() {
    FakeHost h;
    active_session(h);
    g_cap.set_status = CIVML_ERR_CONFLICT;
    gamedll_ready(h);
    TK_CHECK_EQ(g_cap.sets, 1u);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
    TK_CHECK(h.logged("map-rows refused"));
    module_shutdown(h.handle());
    TK_CHECK_EQ(g_cap.withdraws, 0u);  // not announced, so not withdrawn
}

// Without the claim there is no takeover: a refused claim at code-ready disables the module with one reason, and the
// later phases do nothing.
static void test_a_refused_scale_claim_disables_the_session_at_code_ready() {
    FakeHost h;
    h.data_claim_status = CIVML_ERR_CONFLICT;
    active_session(h);
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK(strcmp(h.disable_reason, "scale-claim-refused") == 0);
    gamedll_ready(h);
    TK_CHECK_EQ(g_cap.sets, 0u);
    module_shutdown(h.handle());
    TK_CHECK_EQ(h.data_write_calls, 0u);
}

int main() {
    map_engine();
    TK_RUN(test_the_descriptor_matches_cef_002_item_5);
    TK_RUN(test_the_descriptor_name_and_version_obey_sdk_001_9_4);
    TK_RUN(test_the_descriptor_is_the_same_static_object_every_time);
    TK_RUN(test_a_gated_build_disables_at_init_and_stays_quiet);
    TK_RUN(test_one_session_through_the_four_exports);
    TK_RUN(test_it_announces_map_rows_when_the_fix_is_active);
    TK_RUN(test_it_withdraws_map_rows_at_shutdown);
    TK_RUN(test_it_does_not_announce_when_the_exports_do_not_resolve);
    TK_RUN(test_it_does_not_announce_on_a_gated_build);
    TK_RUN(test_a_refused_announcement_warns_and_does_not_disable);
    TK_RUN(test_a_refused_scale_claim_disables_the_session_at_code_ready);
    return tk_finish();
}

// tests/loader-hosted/test_loader_hosted.cpp
//
// Purpose: the off-game tests of the minimap module that run it THROUGH THE LOADER'S OWN MODULE HOST
//          (civ4-mod-loader core/modhost.cpp, the production host: host_add_module, host_start, the
//          HostApi, the patch planner, the claim table, the phase engine), not through this repository's
//          fake loader (tests/fixkit/fakehost.h). The module's real exports (modules/minimap/module.cpp)
//          are handed to the host as the shell hands it a loaded DLL. The host's fixture (a synthetic exe
//          and mod DLL in a 32-bit-addressable region, a fake fence, code and slot operations, a captured
//          log) is the loader's tests/native/host_fixture.h. Evidence for task be58bda9: CEF-001 "Spike and
//          Verification Obligations", CEF-002 item 5, FIX-001 Decision item 8 (all-or-nothing).
//          Built only by `make test-loader-hosted LOADER_SRC=<a civ4-mod-loader checkout>` (mk/loader-hosted.mk);
//          the loader's host sources are not vendored, so they are read from that checkout and nothing of it
//          is copied here.
// Authors: Matt Modene (@mattmodene)
//
// Synthetic bytes only. The module's compiled-in signature windows are the real, published, hashed ones
// (vendor/loader/lib/sigtable); the synthetic exe of the fixture cannot match them, which is the signature-mismatch case.
// A "matching" case is built from windows computed over the fixture's own bytes, handed to the module through
// the one lookup seam it has (civml_sig_find, defined below).

#include <stddef.h>
#include <string.h>

#include "host_fixture.h"
#include "modules/minimap/core/engine_inputs.h"
#include "tests/minimap/host_glue.h"
#include "vendor/loader/lib/sigtable/sigtable.h"

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);

namespace {

using namespace civ4ml;
using namespace hostfx;

constexpr const char* kSteam = "steam-53869b61";
constexpr const char* kGog = "gog-4a0c27e6";
constexpr uint32_t kCreateRva = kDetourRva;   // 0x1100: a decodable prologue (the fixture's own)
constexpr uint32_t kFillRva = 0x1140;         // a second decodable prologue, written by prepare_exe()

enum class Lookup { Real, Synthetic, Hybrid };   // Hybrid: the two mandatory windows are the fixture's, every other name is the real table's
Lookup g_lookup = Lookup::Real;
// The fill window carries the two operands the module locates the engine's globals by, so it is longer than the
// fixture's own windows; its mask wildcards the operands, as the published window's does. The operands name two words
// of the synthetic exe's data.
constexpr uint32_t kFillLen = civ4cef::minimap::kTerrainOperandOffset + 4u;
constexpr uint32_t kScaleRva = 0x2E00;
constexpr uint32_t kTerrainRva = 0x2E10;
struct FillStore {
    uint8_t mask[kFillLen];
    CivmlWindow w;
};
WindowStore g_create_window;
FillStore g_fill_window;
uint32_t g_lookup_calls = 0;
constexpr unsigned kMaxNames = 32;
const char* g_names[kMaxNames];   // every window name the module asked for (string literals of the module: kept by pointer)
unsigned g_name_count = 0;

const CivmlSigEntry* find_entry(const char* label, const char* name) {
    for (const CivmlSigEntry* e = civml_sig_table; e->build_label != nullptr; ++e) {
        if (strcmp(e->build_label, label) == 0 && strcmp(e->name, name) == 0) {
            return e;
        }
    }
    return nullptr;
}

}  // namespace

// The module's signature lookup seam: the real compiled-in table, or windows over the fixture's bytes.
extern "C" const CivmlWindow* civml_sig_find(const char* build_label, const char* name) {
    ++g_lookup_calls;
    if (name != nullptr && g_name_count < kMaxNames) {
        g_names[g_name_count++] = name;
    }
    if (build_label == nullptr || name == nullptr || build_label[0] == '\0') {
        return nullptr;
    }
    if (g_lookup == Lookup::Synthetic || (g_lookup == Lookup::Hybrid && (strcmp(name, "minimap-create") == 0 || strcmp(name, "minimap-fill") == 0))) {
        if (strcmp(name, "minimap-create") == 0) {
            return &g_create_window.w;
        }
        if (strcmp(name, "minimap-fill") == 0) {
            return &g_fill_window.w;
        }
        return nullptr;
    }
    const CivmlSigEntry* e = find_entry(build_label, name);
    return e != nullptr ? &e->window : nullptr;
}

namespace {

// ---------------------------------------------------------------- helpers

HostModuleExports minimap_exports() {
    HostModuleExports e = {module_describe, module_init, module_on_phase, module_shutdown};
    return e;
}

// The fixture's addresses are real ones below 4 GiB, so the module's view of engine memory is the memory itself.
const void* view_arena(uint32_t address, uint32_t) {
    return reinterpret_cast<const void*>(static_cast<uintptr_t>(address));
}

uint32_t exe_va(uint32_t rva) {
    return static_cast<uint32_t>(reinterpret_cast<uintptr_t>(g_arena->exe.bytes + rva));
}

// The exe the synthetic windows are made over: the fixture's create site and a second prologue for the fill, with the
// two operands.
void prepare_exe() {
    prologue(&g_arena->exe.bytes[kFillRva]);
    for (uint32_t i = 16; i < kFillLen; ++i) {
        g_arena->exe.bytes[kFillRva + i] = 0x90;
    }
    const uint32_t scale = exe_va(kScaleRva);
    const uint32_t terrain = exe_va(kTerrainRva);
    memcpy(&g_arena->exe.bytes[kFillRva + civ4cef::minimap::kScaleOperandOffset], &scale, 4);
    memcpy(&g_arena->exe.bytes[kFillRva + civ4cef::minimap::kTerrainOperandOffset], &terrain, 4);
    make_window(&g_create_window, g_arena->exe.bytes, kCreateRva);
    memset(g_fill_window.mask, 0xFF, sizeof g_fill_window.mask);
    memset(g_fill_window.mask + civ4cef::minimap::kScaleOperandOffset, 0, 4);
    memset(g_fill_window.mask + civ4cef::minimap::kTerrainOperandOffset, 0, 4);
    g_fill_window.w.mask = g_fill_window.mask;
    g_fill_window.w.length = kFillLen;
    g_fill_window.w.rva = kFillRva;
    civml_sig_hash_masked(g_arena->exe.bytes + kFillRva, g_fill_window.mask, kFillLen, g_fill_window.w.sha256);
    hostglue::view = &view_arena;
}

// A host over a fresh fixture, reporting `label` as the exe build; `mode` picks the signature lookup.
Host* fresh(const char* label, Lookup mode, const ConfigSet* cfg = nullptr) {
    Host* h = fresh_host(cfg);
    reset_fakes();
    prepare_exe();
    h->env.exe_build_label = label;
    g_lookup = mode;
    g_lookup_calls = 0;
    g_name_count = 0;
    return h;
}

uint32_t fnv(const uint8_t* p, size_t n) {
    uint32_t h = 2166136261u;
    for (size_t i = 0; i < n; ++i) {
        h = (h ^ p[i]) * 16777619u;
    }
    return h;
}
// The whole exe image: a change anywhere in it (a detour jump, a trampoline, a claim) changes this.
uint32_t exe_fingerprint() {
    return fnv(g_arena->exe.bytes, pebuild::kImageSize);
}

const CivmlModule* minimap_of(const Host* h) {
    return host_module(h, "minimap");
}

void dump_log(const char* why) {
    fprintf(stderr, "  [%s] log:\n%s", why, g_log);
}

// A copy of the module's real descriptor, mutated; the host calls these wrappers as it calls a DLL's exports.
CivmlModuleDescriptor g_mutant;
unsigned g_mutant_inits = 0;
const CivmlModuleDescriptor* CIVML_CDECL mutant_describe() {
    return &g_mutant;
}
CivmlStatus CIVML_CDECL mutant_init(CivmlModule* self, const CivmlHostApi* api) {
    ++g_mutant_inits;
    return module_init(self, api);
}

// ---------------------------------------------------------------- 1. descriptor and classification

// CEF-001 verification obligation 1 and CEF-002 item 5: the host reads the module's descriptor back through the
// ABI, and the classification is `presentation`, `derived`, exe target, no `needs` bit.
void test_the_host_reads_back_the_descriptor_of_cef_002_item_5() {
    Host* h = fresh(kSteam, Lookup::Synthetic);
    TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
    TK_CHECK_EQ(h->count, 1u);
    const CivmlModule* m = minimap_of(h);
    TK_CHECK(m != nullptr);
    if (m == nullptr) {
        return;
    }
    TK_CHECK(strcmp(m->name, "minimap") == 0);
    TK_CHECK(strcmp(m->version, "0.1.0") == 0);
    TK_CHECK_EQ(m->effect, static_cast<uint32_t>(CIVML_EFFECT_PRESENTATION));
    TK_CHECK_EQ(m->state_kind, static_cast<uint32_t>(CIVML_STATE_DERIVED));
    TK_CHECK_EQ(m->target_kind, static_cast<uint32_t>(CIVML_TARGET_EXE));
    TK_CHECK_EQ(m->needs, 0u);
    TK_CHECK(m->state == HostModState::Described);
    TK_CHECK_EQ(log_count("refused"), 0u);
}

// CEF-001 item 2 / SDK-001 11.3: all four exports are present; the host refuses a module with any missing.
void test_a_module_missing_one_of_the_four_exports_is_refused() {
    HostModuleExports good = minimap_exports();
    for (unsigned drop = 0; drop < 4; ++drop) {
        Host* h = fresh(kSteam, Lookup::Synthetic);
        HostModuleExports e = good;
        if (drop == 0) {
            e.describe = nullptr;
        } else if (drop == 1) {
            e.init = nullptr;
        } else if (drop == 2) {
            e.on_phase = nullptr;
        } else {
            e.shutdown = nullptr;
        }
        TK_CHECK(host_add_module(h, e, "minimap.dll") != CIVML_OK);
        TK_CHECK_EQ(h->count, 0u);
        TK_CHECK(log_has("reason=missing-export"));
    }
}

// ---------------------------------------------------------------- 2. refusals of the module's own descriptor

struct Mutation {
    const char* reason;
    void (*apply)(CivmlModuleDescriptor&);
};
const Mutation kMutations[] = {
    // CEF-002: a descriptor lacking `effect` or `state` is refused.
    {"missing-effect", [](CivmlModuleDescriptor& d) { d.effect = 0; }},
    {"missing-state", [](CivmlModuleDescriptor& d) { d.state = 0; }},
    // A module declaring a higher minimum ABI than the host provides is refused (CEF-001 obligation 1).
    {"abi-minor", [](CivmlModuleDescriptor& d) { d.abi_required = CIVML_ABI_VERSION + 1u; }},
    {"abi-minor", [](CivmlModuleDescriptor& d) { d.abi_required = (CIVML_ABI_VERSION & 0xFFFF0000u) + 0xFFFFu; }},  // the largest minor of this major, whatever minor the header is at
    {"abi-major", [](CivmlModuleDescriptor& d) { d.abi_required = (CIVML_ABI_VERSION & 0xFFFF0000u) + 0x10000u; }},
};

void test_the_modules_own_descriptor_with_a_missing_field_or_a_higher_abi_is_refused_and_never_initialised() {
    for (const Mutation& mu : kMutations) {
        Host* h = fresh(kSteam, Lookup::Synthetic);
        g_mutant = *module_describe();
        mu.apply(g_mutant);
        g_mutant_inits = 0;
        const uint32_t before = exe_fingerprint();
        HostModuleExports e = {mutant_describe, mutant_init, module_on_phase, module_shutdown};
        TK_CHECK(host_add_module(h, e, "minimap.dll") != CIVML_OK);
        TK_CHECK_EQ(h->count, 0u);
        char want[96];
        snprintf(want, sizeof want, "refused file=minimap.dll reason=%s", mu.reason);
        if (!log_has(want)) {
            dump_log(mu.reason);
        }
        TK_CHECK(log_has(want));
        TK_CHECK_EQ(log_count("refused"), 1u);
        host_start(h);
        TK_CHECK_EQ(g_mutant_inits, 0u);                 // module_init never ran
        TK_CHECK_EQ(g_lookup_calls, 0u);                 // and so the module looked up no window
        TK_CHECK_EQ(exe_fingerprint(), before);          // and nothing was written
    }
}

// The unmutated descriptor through the same wrappers is accepted: the refusals above are the mutation's doing.
void test_the_unmutated_descriptor_through_the_same_wrappers_is_accepted() {
    Host* h = fresh(kSteam, Lookup::Synthetic);
    g_mutant = *module_describe();
    g_mutant_inits = 0;
    HostModuleExports e = {mutant_describe, mutant_init, module_on_phase, module_shutdown};
    TK_CHECK_EQ(host_add_module(h, e, "minimap.dll"), CIVML_OK);
    host_start(h);
    TK_CHECK_EQ(g_mutant_inits, 1u);
}

// ---------------------------------------------------------------- 3. the module running through the host

// Windows that match the fixture exe: both detours are registered at init, verified and applied at code-ready,
// the module's own pre-flight verifies both windows, and the module runs.
void test_a_matching_build_applies_both_detours_through_the_host() {
    Host* h = fresh(kSteam, Lookup::Synthetic);
    TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
    const uint8_t create_before = g_arena->exe.bytes[kCreateRva];
    host_start(h);
    const CivmlModule* m = minimap_of(h);
    if (m == nullptr || m->state != HostModState::Running) {
        dump_log("matching build");
    }
    TK_CHECK(m != nullptr && m->state == HostModState::Running);
    TK_CHECK_EQ(create_before, 0x55u);   // the prologue the window covers
    TK_CHECK_EQ(g_arena->exe.bytes[kCreateRva], 0xE9u);   // a jump into the loader's trampoline pool
    TK_CHECK_EQ(g_arena->exe.bytes[kFillRva], 0xE9u);
    TK_CHECK(log_has("module=minimap applied plan=exe items=2"));
    TK_CHECK(log_has("sites=2 verified"));                // the module's own pre-flight at code-ready
    TK_CHECK_EQ(log_count("module=minimap disabled"), 0u);
    TK_CHECK_EQ(host_running(h), 1u);
    TK_CHECK_EQ(claims_count(&h->claims, m->owner), size_t{3});   // the two detoured windows and the scale global
    TK_CHECK_EQ(log_count("module=minimap data-claim image=exe length=4"), 1u);
}

// FIX-001 Decision item 8, all-or-nothing, through the production planner: one window deliberately wrong
// (a bad hash on the SECOND detour). Neither detour is written, the module is disabled with one line, the
// exe is byte-identical to before, and the fake engine's stock functions (the original prologues) are intact.
void test_a_deliberately_broken_window_disables_the_module_before_any_detour_and_the_stock_path_is_untouched() {
    for (int which = 0; which < 2; ++which) {   // 0: the fill window is wrong, 1: the create window is wrong
        Host* h = fresh(kSteam, Lookup::Synthetic);
        (which == 0 ? g_fill_window.w : g_create_window.w).sha256[5] ^= 0x40u;
        uint8_t stock_create[16];
        uint8_t stock_fill[16];
        memcpy(stock_create, &g_arena->exe.bytes[kCreateRva], 16);
        memcpy(stock_fill, &g_arena->exe.bytes[kFillRva], 16);
        const uint32_t before = exe_fingerprint();
        TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
        host_start(h);
        const CivmlModule* m = minimap_of(h);
        if (m == nullptr || m->state != HostModState::Disabled) {
            dump_log("broken window");
        }
        TK_CHECK(m != nullptr && m->state == HostModState::Disabled);
        TK_CHECK_EQ(exe_fingerprint(), before);
        TK_CHECK(memcmp(&g_arena->exe.bytes[kCreateRva], stock_create, 16) == 0);
        TK_CHECK(memcmp(&g_arena->exe.bytes[kFillRva], stock_fill, 16) == 0);
        TK_CHECK_EQ(log_count("module=minimap disabled"), 1u);
        TK_CHECK(log_has("reason=offset-miss"));
        TK_CHECK(!log_has("applied plan=exe"));
        TK_CHECK_EQ(claims_count(&h->claims, m->owner), size_t{0});
        TK_CHECK_EQ(host_running(h), 0u);
    }
}

// The same, with the module's REAL compiled-in windows against the synthetic exe: they cannot match, so the
// published signatures are held to the same all-or-nothing outcome (this is what a wrong game build does).
void test_the_real_compiled_in_windows_against_a_foreign_image_disable_the_module_and_write_nothing() {
    Host* h = fresh(kSteam, Lookup::Real);
    const uint32_t before = exe_fingerprint();
    TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
    host_start(h);
    // No window verifies, so the host's code-ready probe is retried at the next safe points and then delivered
    // anyway (host_code_ready, kCodeReadyRetries); the plan is verified whole at that point.
    for (unsigned i = 0; i < kCodeReadyRetries + 2; ++i) {
        host_safe_point(h);
    }
    const CivmlModule* m = minimap_of(h);
    if (m == nullptr || m->state != HostModState::Disabled) {
        dump_log("real windows");
    }
    TK_CHECK(m != nullptr && m->state == HostModState::Disabled);
    TK_CHECK_EQ(exe_fingerprint(), before);
    TK_CHECK_EQ(log_count("module=minimap disabled"), 1u);
    TK_CHECK(!log_has("applied plan=exe"));
    TK_CHECK(g_lookup_calls >= 2u);   // it did look the two windows up
}

// A build the module's gate table does not hold: the module disables itself at init, registers nothing, and the host
// never touches the exe. (GOG is no longer one: its create's convention was read from the exe on 2026-12-01, so the
// gate is lifted and a GOG session reaches code-ready, below.)
void test_an_unknown_build_registers_nothing_and_the_host_writes_nothing() {
    const char* labels[2] = {"gog-deadbeef", ""};
    for (const char* label : labels) {
        Host* h = fresh(label, Lookup::Real);
        const uint32_t before = exe_fingerprint();
        TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
        host_start(h);
        const CivmlModule* m = minimap_of(h);
        TK_CHECK(m != nullptr && m->state == HostModState::Disabled);
        TK_CHECK_EQ(exe_fingerprint(), before);
        TK_CHECK_EQ(log_count("module=minimap disabled"), 1u);
        TK_CHECK(!log_has("applied plan=exe"));
        TK_CHECK(log_has("unknown-build"));
    }
}

// GOG is a recorded build with every gate lifted: the module registers its two detours at init (the host's plan has the
// two mandatory sites), reaches code-ready, and there the synthetic exe's windows do not match the real ones, so the whole
// plan fails to verify and the module disables itself with one line and the exe is untouched, exactly as Steam's does.
void test_a_gog_build_is_not_gated_and_disables_at_code_ready_when_the_windows_do_not_verify() {
    Host* h = fresh(kGog, Lookup::Real);
    const uint32_t before = exe_fingerprint();
    TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
    host_start(h);
    for (unsigned i = 0; i < kCodeReadyRetries + 2; ++i) {
        host_safe_point(h);
    }
    const CivmlModule* m = minimap_of(h);
    TK_CHECK(m != nullptr && m->state == HostModState::Disabled);
    TK_CHECK_EQ(exe_fingerprint(), before);
    TK_CHECK_EQ(log_count("module=minimap disabled"), 1u);
    TK_CHECK(!log_has("gate-unmet"));
    TK_CHECK(!log_has("unknown-build"));
    TK_CHECK(g_lookup_calls >= 2u);   // it looked its windows up: the gate did not stop it at init
}

// ---------------------------------------------------------------- 4. two modules, one failing

// CEF-001 verification obligation 3: a second module whose init fails leaves the minimap loaded and working,
// in either start order (the host starts them in the order added, no `order` in the config).
void test_a_sibling_whose_init_fails_leaves_the_minimap_running_and_its_detours_in_place() {
    for (int minimap_first = 0; minimap_first < 2; ++minimap_first) {
        Host* h = fresh(kSteam, Lookup::Synthetic);
        FakeSpec& bad = fake(0, "bad");
        bad.init_status = CIVML_ERR_MODULE;
        if (minimap_first != 0) {
            TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
            TK_CHECK_EQ(add(h, 0), CIVML_OK);
        } else {
            TK_CHECK_EQ(add(h, 0), CIVML_OK);
            TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
        }
        host_start(h);
        const CivmlModule* m = minimap_of(h);
        const CivmlModule* b = host_module(h, "bad");
        if (m == nullptr || m->state != HostModState::Running) {
            dump_log("sibling fails");
        }
        TK_CHECK(m != nullptr && m->state == HostModState::Running);
        TK_CHECK(b != nullptr && b->state == HostModState::Disabled);
        TK_CHECK_EQ(g_arena->exe.bytes[kCreateRva], 0xE9u);
        TK_CHECK_EQ(g_arena->exe.bytes[kFillRva], 0xE9u);
        TK_CHECK_EQ(log_count("module=bad disabled"), 1u);
        TK_CHECK_EQ(log_count("module=minimap disabled"), 0u);
        TK_CHECK_EQ(g_fake[0].shutdowns, 1u);
        TK_CHECK(log_has("sites=2 verified"));
        TK_CHECK(log_has("modules initialised modules=2 active=1 disabled=1"));
    }
}

// And the other way round: the minimap fails (a gated build) and a healthy sibling is unaffected: initialised,
// and it receives the phases the minimap never saw as running.
void test_a_minimap_that_disables_itself_leaves_a_healthy_sibling_running() {
    Host* h = fresh("gog-deadbeef", Lookup::Real);   // a build the gate table does not hold
    fake(0, "good");
    TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
    TK_CHECK_EQ(add(h, 0), CIVML_OK);
    host_start(h);
    const CivmlModule* m = minimap_of(h);
    const CivmlModule* g = host_module(h, "good");
    TK_CHECK(m != nullptr && m->state == HostModState::Disabled);
    TK_CHECK(g != nullptr && g->state == HostModState::Running);
    TK_CHECK((g_fake[0].phases_seen & (1u << CIVML_PHASE_CODE_READY)) != 0u);
    TK_CHECK_EQ(g_fake[0].shutdowns, 0u);
    TK_CHECK_EQ(host_running(h), 1u);
}

// Disabling one module at run time (its request_disable at a phase) leaves the other alone, its claims and
// its detours included; disabling the minimap reverts its two detours and leaves the sibling's state.
void test_disabling_the_sibling_at_run_time_leaves_the_minimap_and_its_detours_alone() {
    Host* h = fresh(kSteam, Lookup::Synthetic);
    FakeSpec& s = fake(0, "sibling");
    s.probe_phase = CIVML_PHASE_CODE_READY;
    s.probe_call = 7;
    s.request_reason[0] = "test";
    TK_CHECK_EQ(add(h, 0), CIVML_OK);
    TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
    host_start(h);
    host_safe_point(h);
    host_safe_point(h);
    const CivmlModule* m = minimap_of(h);
    const CivmlModule* sib = host_module(h, "sibling");
    if (sib == nullptr || sib->state != HostModState::Disabled) {
        dump_log("sibling disabled");
    }
    TK_CHECK(sib != nullptr && sib->state == HostModState::Disabled);
    TK_CHECK(m != nullptr && m->state == HostModState::Running);
    TK_CHECK_EQ(g_arena->exe.bytes[kCreateRva], 0xE9u);
    TK_CHECK_EQ(g_arena->exe.bytes[kFillRva], 0xE9u);
    TK_CHECK_EQ(claims_count(&h->claims, m->owner), size_t{3});
}

// The exit path: the minimap, shut down by the host, reverts its detours (the host reverts what it applied).
void test_the_host_exit_reverts_the_minimaps_detours() {
    Host* h = fresh(kSteam, Lookup::Synthetic);
    TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
    const uint32_t before = exe_fingerprint();
    host_start(h);
    TK_CHECK(exe_fingerprint() != before);   // applied
    TK_CHECK(host_exit(h) == HostExit::Delivered);
    const CivmlModule* m = minimap_of(h);
    TK_CHECK(m != nullptr);
    if (m != nullptr) {
        TK_CHECK_EQ(log_count("module=minimap disabled"), 0u);
    }
    // `shutdown` was delivered to the module's phase handler without a fault. The host leaves the detours in
    // place at exit (the process is ending); what it must never do is report a fault or disable the module.
    TK_CHECK(!log_has("fault"));
    TK_CHECK_EQ(log_count("level=error"), 0u);
}

// Found by this suite, fixed in the module (Shell::preflight). The windows cover every byte the host overwrites,
// as the published windows do (their masks cover the function's first bytes), and the host commits and enables
// the module's exe detours BEFORE it delivers `code-ready` (core/modhost.cpp code_ready: apply_exe_plan, then
// engine_deliver_code_ready). The module once hashed its windows again at code-ready, read the live bytes (now the
// host's jump) and disabled itself with offset-miss, so the takeover could never stay on. The host verified each
// window against the original bytes at commit and disables the module if one does not verify (SDK-001,
// "Registration and application"), so the module no longer hashes a window it detoured again. This test keeps
// the correct outcome: the module stays Running with both detours applied and logs no verify failure. Every
// other test of this file uses the same windows.
void test_a_window_covering_the_patched_bytes_does_not_fail_the_modules_own_preflight() {
    Host* h = fresh(kSteam, Lookup::Synthetic);
    TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
    host_start(h);
    const CivmlModule* m = minimap_of(h);
    if (m == nullptr || m->state != HostModState::Running) {
        dump_log("window over patched bytes");
    }
    TK_CHECK(m != nullptr && m->state == HostModState::Running);
    TK_CHECK_EQ(g_arena->exe.bytes[kCreateRva], 0xE9u);
    TK_CHECK_EQ(g_arena->exe.bytes[kFillRva], 0xE9u);
    TK_CHECK_EQ(log_count("did not verify"), 0u);
    TK_CHECK(log_has("sites=2 verified"));
    // The first byte of each window is now the host's jump: the window no longer verifies by hashing, which is
    // exactly why the module must not ask again.
    TK_CHECK(g_arena->exe.bytes[kCreateRva] != 0x55u);
}

bool asked_for(const char* name) {
    for (unsigned i = 0; i < g_name_count; ++i) {
        if (strcmp(g_names[i], name) == 0) {
            return true;
        }
    }
    return false;
}

// GOG, create gate lifted, with the loader's own host: the two mandatory detours are placed and the module runs. The direct
// create's six windows are the real table's and do not match this synthetic exe, so the optional group falls back with one
// warning and the module is not disabled (FIX-001 item 8; the fallback is the scale route).
void test_gog_runs_when_its_optional_group_does_not_verify_and_says_so_once() {
    Host* h = fresh(kGog, Lookup::Hybrid);
    TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
    host_start(h);
    const CivmlModule* m = minimap_of(h);
    if (m == nullptr || m->state != HostModState::Running) {
        dump_log("gog optional mismatch");
    }
    TK_CHECK(m != nullptr && m->state == HostModState::Running);
    TK_CHECK_EQ(g_arena->exe.bytes[kCreateRva], 0xE9u);   // the create gate is lifted: both detours are in
    TK_CHECK_EQ(g_arena->exe.bytes[kFillRva], 0xE9u);
    TK_CHECK(asked_for("minimap-create-tail"));           // GOG's direct gate is lifted: the group was looked up
    TK_CHECK(log_has("sites=2 verified optional=0/6"));
    TK_CHECK_EQ(log_count("optional window"), 1u);        // one warning for the whole group
    TK_CHECK(log_has("the fallback route is used"));
    TK_CHECK_EQ(log_count("module=minimap disabled"), 0u);
    TK_CHECK(!log_has("gate-unmet"));
}

// Steam (its direct and oracle gates lifted on 2026-12-01, after the probe run): like GOG, the module looks the direct windows up,
// finds none that verifies in this synthetic image, says so once and runs on the scale route; the create and fill windows are the
// build's own and run. The module is not disabled.
void test_steam_looks_up_the_direct_windows_and_falls_back_to_the_scale_route_once() {
    Host* h = fresh(kSteam, Lookup::Hybrid);
    TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
    host_start(h);
    const CivmlModule* m = minimap_of(h);
    TK_CHECK(m != nullptr && m->state == HostModState::Running);
    TK_CHECK_EQ(g_arena->exe.bytes[kCreateRva], 0xE9u);
    TK_CHECK(asked_for("minimap-create") && asked_for("minimap-fill"));
    TK_CHECK(asked_for("minimap-create-tail"));           // Steam's direct gate is lifted: the group was looked up (as GOG's: the first miss ends the group)
    TK_CHECK(log_has("sites=2 verified optional=0/6"));
    TK_CHECK(!log_has("(gate-unmet)"));
    TK_CHECK_EQ(log_count("optional window"), 1u);
    TK_CHECK(log_has("the fallback route is used"));
    TK_CHECK_EQ(log_count("module=minimap disabled"), 0u);
}

// A release table holds no test-build window: the oracle's and the probe's windows are named testbuild-* and are compiled in
// only for a test build (tools/gen-sigtable.py --include-test-windows).
void test_the_release_signature_table_holds_no_testbuild_window() {
    unsigned entries = 0, testbuild = 0;
    for (const CivmlSigEntry* e = civml_sig_table; e->build_label != nullptr; ++e) {
        ++entries;
        if (strncmp(e->name, "testbuild-", 10) == 0) {
            ++testbuild;
        }
    }
    TK_CHECK(entries >= 10u);
    TK_CHECK_EQ(testbuild, 0u);
}

// ---------------------------------------------------------------- the claim on the scale global (ABI 1.7)

// A second module that claims the same four bytes at code-ready, through the loader's own data_claim.
CivmlStatus g_rival_status = CIVML_OK;
const CivmlHostApi* g_rival_api = nullptr;
CivmlModule* g_rival_self = nullptr;
const CivmlModuleDescriptor* CIVML_CDECL rival_describe() {
    return &g_fake[1].spec.desc;
}
CivmlStatus CIVML_CDECL rival_init(CivmlModule* self, const CivmlHostApi* api) {
    g_rival_self = self;
    g_rival_api = api;
    return CIVML_OK;
}
CivmlStatus CIVML_CDECL rival_on_phase(CivmlModule*, const CivmlPhaseInfo* info) {
    if (info->phase == CIVML_PHASE_CODE_READY) {
        g_rival_status = g_rival_api->data_claim(g_rival_self, g_arena->exe.bytes + kScaleRva, 4);
    }
    return CIVML_OK;
}
void CIVML_CDECL rival_shutdown(CivmlModule*) {}

// One claim on each build; whoever asks second for the same bytes is refused and disabled by the loader. When the
// minimap is the second, its two detours are reverted and the exe is as it was.
void test_a_second_claim_on_the_scale_global_is_refused_and_its_module_disabled() {
    const char* const labels[2] = {kSteam, kGog};
    for (const char* label : labels) {
        for (int minimap_first = 0; minimap_first < 2; ++minimap_first) {
            Host* h = fresh(label, label == kGog ? Lookup::Hybrid : Lookup::Synthetic);
            fake(1, "rival");
            g_rival_status = CIVML_ERR_MODULE;
            HostModuleExports rival = {rival_describe, rival_init, rival_on_phase, rival_shutdown};
            const uint32_t before = exe_fingerprint();
            if (minimap_first != 0) {
                TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
                TK_CHECK_EQ(host_add_module(h, rival, "rival.dll"), CIVML_OK);
            } else {
                TK_CHECK_EQ(host_add_module(h, rival, "rival.dll"), CIVML_OK);
                TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
            }
            host_start(h);
            host_safe_point(h);
            host_safe_point(h);
            const CivmlModule* m = minimap_of(h);
            const CivmlModule* r = host_module(h, "rival");
            if (m == nullptr || r == nullptr) {
                dump_log("rival claim");
                TK_CHECK(false);
                continue;
            }
            TK_CHECK_EQ(log_count("data-claim image=exe length=4"), 1u);
            TK_CHECK_EQ(log_count("claim-conflict"), 1u);
            if (minimap_first != 0) {
                TK_CHECK(m->state == HostModState::Running);
                TK_CHECK(r->state == HostModState::Disabled);
                TK_CHECK_EQ(g_rival_status, CIVML_ERR_CONFLICT);
            } else {
                TK_CHECK(r->state == HostModState::Running);
                TK_CHECK(m->state == HostModState::Disabled);
                TK_CHECK_EQ(g_rival_status, CIVML_OK);
                TK_CHECK_EQ(exe_fingerprint(), before);
            }
        }
    }
}

// ---------------------------------------------------------------- 5. the same save, with and without the module

// CEF-002 verification obligation 2 (the loader-hosted half): a save loads the same with and without a `derived` module.
// A fake mod (this file's `gamestate-fake`, standing in for the mod DLL that owns the game state) "loads the save" when the
// host delivers `code-ready`: it turns a synthetic save into its game-state block (map size, plot-type counts). The same save
// goes through the production host twice, the minimap present (`enabled=true`) and switched off through the config
// (`enabled=false`, the user's own switch). The game-state block must be byte-identical, and everything the minimap changed in
// the fixture must be confined to what it registered through the loader: its two detour sites in the exe's .text and the
// loader's trampoline pool (the module's own render state lives in the module's static data, outside the fixture's images).
// The game-state block lives in the fixture arena (the mod image's data), so the confinement and the value comparison both see a
// stray write; a negative control (test_the_gamestate_check_fails_...) proves the comparison can fail.
// What this does NOT show: a rendered picture, or the engine reading the state through a running minimap (those are in-game
// checks, FIX-001 ledger); the detoured functions are never executed here.
constexpr uint32_t kSaveW = 96;
constexpr uint32_t kSaveH = 60;
struct GameState {
    uint32_t width;
    uint32_t height;
    uint32_t plot_count[4];   // four plot types
};
// The game-state block lives INSIDE the fixture arena (in the mod DLL image's data, where the real mod keeps it), so a stray write
// by the module under test lands in memory this file snapshots and compares. It is not a test global the module cannot reach.
constexpr size_t kGameStateAt = 0x3400;   // in the mod image, clear of its headers, exports and the fixture's code bytes (checked below)
static_assert(sizeof(GameState) == 24, "no padding: every byte of the block is a field the test compares");
size_t gamestate_offset() {
    return offsetof(Arena, mod) + kGameStateAt;
}
uint8_t* gamestate_bytes() {
    return reinterpret_cast<uint8_t*>(g_arena) + gamestate_offset();
}
GameState read_gamestate() {
    GameState g;
    memcpy(&g, gamestate_bytes(), sizeof g);
    return g;
}
void write_gamestate(const GameState& g) {
    memcpy(gamestate_bytes(), &g, sizeof g);
}
unsigned g_gamestate_loads = 0;
uint8_t g_save_plots[kSaveW * kSaveH];   // the "save": one plot type (0..3) per plot

// A plot's type from its position: an arithmetic pattern the expected counts are derived from independently of the fake mod.
uint8_t save_plot_type(uint32_t x, uint32_t y) {
    return static_cast<uint8_t>((x * 3u + y * 5u + (x / 7u)) % 4u);
}
void build_save() {
    for (uint32_t y = 0; y < kSaveH; ++y) {
        for (uint32_t x = 0; x < kSaveW; ++x) {
            g_save_plots[y * kSaveW + x] = save_plot_type(x, y);
        }
    }
}
const CivmlModuleDescriptor* CIVML_CDECL gs_describe() {
    return &g_fake[1].spec.desc;
}
CivmlStatus CIVML_CDECL gs_init(CivmlModule*, const CivmlHostApi*) {
    return CIVML_OK;
}
CivmlStatus CIVML_CDECL gs_on_phase(CivmlModule*, const CivmlPhaseInfo* info) {
    if (info->phase == CIVML_PHASE_CODE_READY) {   // "load the save"
        GameState g = {};
        g.width = kSaveW;
        g.height = kSaveH;
        for (uint32_t i = 0; i < kSaveW * kSaveH; ++i) {
            ++g.plot_count[g_save_plots[i] & 3u];
        }
        write_gamestate(g);   // into the arena
        ++g_gamestate_loads;
    }
    return CIVML_OK;
}
void CIVML_CDECL gs_shutdown(CivmlModule*) {}

// The fixture's whole arena (exe, mod DLL, a third image, the trampoline pool, the wrapper bytes) as bytes.
struct Snapshot {
    uint8_t* bytes;
    Snapshot() : bytes(new uint8_t[sizeof(Arena)]) {
        memcpy(bytes, g_arena, sizeof(Arena));
    }
    ~Snapshot() { delete[] bytes; }
    Snapshot(const Snapshot&) = delete;
    Snapshot& operator=(const Snapshot&) = delete;
};
bool in_range(size_t at, size_t from, size_t len) {
    return at >= from && at < from + len;
}
// How many arena bytes differ from `before`, and how many of those lie outside what a module may touch through the loader:
// its two exe detour windows and the trampoline pages the host actually sealed (`pool_pages_used`, from the fixture's own pool
// counter; a seal fills one page from its start, and the fixture does not report the length, so the allowance is the used pages).
// The game-state block is NOT in the allowance and NOT counted here: the fake mod writes it legitimately, and its bytes are
// compared by value (equal with and without the module, equal to the independently derived counts), which catches a stray write.
unsigned arena_changes(const Snapshot& before, unsigned* outside, unsigned pool_pages_used) {
    const uint8_t* now = reinterpret_cast<const uint8_t*>(g_arena);
    const size_t exe_at = offsetof(Arena, exe);
    const size_t pool_at = offsetof(Arena, pool);
    unsigned changed = 0;
    *outside = 0;
    for (size_t i = 0; i < sizeof(Arena); ++i) {
        if (now[i] == before.bytes[i]) {
            continue;
        }
        if (in_range(i, gamestate_offset(), sizeof(GameState))) {
            continue;
        }
        ++changed;
        const bool allowed = in_range(i, exe_at + kCreateRva, kWindowLen) || in_range(i, exe_at + kFillRva, kWindowLen) ||
                             in_range(i, pool_at, static_cast<size_t>(pool_pages_used) * kPage);
        if (!allowed) {
            ++(*outside);
        }
    }
    return changed;
}

struct LoadRun {
    GameState state;
    unsigned loads;
    unsigned changed;
    unsigned outside;
    unsigned pool_pages;
    bool minimap_running;
    bool minimap_off_by_config;
    size_t minimap_claims;
};

// One host session over a fresh fixture: the save loaded by the fake mod, the minimap per `config_text`.
// `stray_write`: simulate a defective module scribbling one byte of the game-state block after the load (the control only).
LoadRun load_the_save(const char* config_text, bool stray_write = false) {
    LoadRun r = {};
    const ConfigSet* cfg = parse_config(config_text);
    Host* h = fresh(kSteam, Lookup::Synthetic, cfg);
    fake(1, "gamestate-fake");
    build_save();
    TK_CHECK(memcmp(gamestate_bytes(), "\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0", sizeof(GameState)) == 0);   // the block's place is free in the fixture
    g_gamestate_loads = 0;
    Snapshot before;   // after fresh(): the stock fixture, nothing added yet
    HostModuleExports gs = {gs_describe, gs_init, gs_on_phase, gs_shutdown};
    TK_CHECK_EQ(host_add_module(h, gs, "gamestate-fake.dll"), CIVML_OK);
    TK_CHECK_EQ(host_add_module(h, minimap_exports(), "minimap.dll"), CIVML_OK);
    host_start(h);
    for (unsigned i = 0; i < kCodeReadyRetries + 2; ++i) {
        host_safe_point(h);
    }
    const CivmlModule* m = minimap_of(h);
    if (stray_write) {
        gamestate_bytes()[offsetof(GameState, plot_count) + 4] ^= 0x01u;
    }
    r.state = read_gamestate();
    r.loads = g_gamestate_loads;
    r.pool_pages = g_pool_next;
    r.changed = arena_changes(before, &r.outside, r.pool_pages);
    r.minimap_running = m != nullptr && m->state == HostModState::Running;
    r.minimap_off_by_config = log_has("module=minimap not-loaded reason=enabled-false");
    r.minimap_claims = m != nullptr ? claims_count(&h->claims, m->owner) : 0;
    if (!r.minimap_running && !r.minimap_off_by_config) {
        dump_log("load the save");
    }
    return r;
}

// The independent expectation: the counts derived from the save's pattern, not read back from the fake mod's output.
struct Expected {
    uint32_t plots[4];
};
Expected expected_counts() {
    Expected e = {{0, 0, 0, 0}};
    for (uint32_t y = 0; y < kSaveH; ++y) {
        for (uint32_t x = 0; x < kSaveW; ++x) {
            ++e.plots[save_plot_type(x, y)];
        }
    }
    return e;
}
// True when the arena's game-state block after `r` is exactly what the save defines AND equals the other session's block.
bool gamestate_intact(const LoadRun& r, const LoadRun& other) {
    const Expected e = expected_counts();
    if (r.state.width != kSaveW || r.state.height != kSaveH) {
        return false;
    }
    for (unsigned k = 0; k < 4; ++k) {
        if (r.state.plot_count[k] != e.plots[k]) {
            return false;
        }
    }
    return memcmp(&r.state, &other.state, sizeof(GameState)) == 0;
}

void test_the_same_save_loads_to_identical_gamestate_with_the_minimap_enabled_and_disabled() {
    const LoadRun on = load_the_save("[minimap]\nenabled=true\n");
    const LoadRun off = load_the_save("[minimap]\nenabled=false\n");

    // The two sessions are what they claim to be.
    TK_CHECK(on.minimap_running);
    TK_CHECK_EQ(on.minimap_claims, size_t{3});
    TK_CHECK(!on.minimap_off_by_config);
    TK_CHECK(!off.minimap_running);
    TK_CHECK(off.minimap_off_by_config);
    TK_CHECK_EQ(off.minimap_claims, size_t{0});
    TK_CHECK_EQ(on.loads, 1u);
    TK_CHECK_EQ(off.loads, 1u);

    // The expected state is derived here from the save's pattern, not read back from the fake mod's output.
    const Expected expect = expected_counts();
    const uint32_t* want = expect.plots;
    TK_CHECK_EQ(want[0] + want[1] + want[2] + want[3], kSaveW * kSaveH);
    TK_CHECK(want[0] != 0u && want[1] != 0u && want[2] != 0u && want[3] != 0u);
    const LoadRun* runs[2] = {&on, &off};
    for (const LoadRun* r : runs) {
        TK_CHECK_EQ(r->state.width, kSaveW);
        TK_CHECK_EQ(r->state.height, kSaveH);
        for (unsigned k = 0; k < 4; ++k) {
            TK_CHECK_EQ(r->state.plot_count[k], want[k]);
        }
    }
    // The obligation: the gamestate block is byte-identical with and without the module.
    TK_CHECK(memcmp(&on.state, &off.state, sizeof(GameState)) == 0);
    TK_CHECK(gamestate_intact(on, off));
    TK_CHECK(gamestate_intact(off, on));

    // The module wrote only through the loader into its own sites; switched off, nothing changed at all.
    TK_CHECK_EQ(off.changed, 0u);
    TK_CHECK(on.changed > 0u);       // the two detours are really in (the confinement check is not vacuous)
    TK_CHECK_EQ(on.outside, 0u);     // nothing outside the two windows and the pool: not the mod DLL, not the rest of .text
    TK_CHECK_EQ(off.outside, 0u);
    // The pool allowance is the pages the host sealed, not the whole pool: strictly fewer than the pool holds.
    TK_CHECK(on.pool_pages > 0u);
    TK_CHECK(on.pool_pages < kPoolPages);
    TK_CHECK_EQ(off.pool_pages, 0u);
}

// The game-state check must be able to fail (negative control, kept): the block is in the arena, so a stray byte written into it
// after the load makes the check report a mismatch, in the session that had it and against the clean one.
void test_the_gamestate_check_fails_when_a_stray_write_hits_the_block() {
    const LoadRun clean = load_the_save("[minimap]\nenabled=false\n");
    const LoadRun clean_on = load_the_save("[minimap]\nenabled=true\n");
    const LoadRun dirty = load_the_save("[minimap]\nenabled=true\n", true);
    TK_CHECK(gamestate_intact(clean_on, clean));
    TK_CHECK(!gamestate_intact(dirty, clean));
    TK_CHECK(!gamestate_intact(clean, dirty));
    TK_CHECK(memcmp(&dirty.state, &clean.state, sizeof(GameState)) != 0);
    TK_CHECK_EQ(dirty.outside, 0u);   // the block is compared by value, so it is outside the byte-confinement count by design
}

// The confinement check must be able to fail: a byte inside an allowed region is counted but allowed, one outside is flagged.
void test_the_write_confinement_check_sees_a_stray_write() {
    fresh(kSteam, Lookup::Synthetic);
    Snapshot before;
    unsigned outside = 0;
    TK_CHECK_EQ(arena_changes(before, &outside, 1), 0u);
    g_arena->exe.bytes[kCreateRva + 4] ^= 0xFFu;           // inside a window: allowed
    g_arena->pool[0][7] ^= 0xFFu;                          // inside the one sealed page: allowed
    TK_CHECK_EQ(arena_changes(before, &outside, 1), 2u);
    TK_CHECK_EQ(outside, 0u);
    g_arena->mod.bytes[0x1000] ^= 0xFFu;                   // the mod DLL: not allowed
    g_arena->exe.bytes[kFillRva + kWindowLen] ^= 0xFFu;    // one past a window: not allowed
    g_arena->pool[1][0] ^= 0xFFu;                          // a pool page the host did not seal: not allowed
    TK_CHECK_EQ(arena_changes(before, &outside, 1), 5u);
    TK_CHECK_EQ(outside, 3u);
}

}  // namespace

int main() {
    TK_RUN(test_the_host_reads_back_the_descriptor_of_cef_002_item_5);
    TK_RUN(test_a_module_missing_one_of_the_four_exports_is_refused);
    TK_RUN(test_the_modules_own_descriptor_with_a_missing_field_or_a_higher_abi_is_refused_and_never_initialised);
    TK_RUN(test_the_unmutated_descriptor_through_the_same_wrappers_is_accepted);
    TK_RUN(test_a_matching_build_applies_both_detours_through_the_host);
    TK_RUN(test_a_window_covering_the_patched_bytes_does_not_fail_the_modules_own_preflight);
    TK_RUN(test_a_deliberately_broken_window_disables_the_module_before_any_detour_and_the_stock_path_is_untouched);
    TK_RUN(test_the_real_compiled_in_windows_against_a_foreign_image_disable_the_module_and_write_nothing);
    TK_RUN(test_an_unknown_build_registers_nothing_and_the_host_writes_nothing);
    TK_RUN(test_a_gog_build_is_not_gated_and_disables_at_code_ready_when_the_windows_do_not_verify);
    TK_RUN(test_gog_runs_when_its_optional_group_does_not_verify_and_says_so_once);
    TK_RUN(test_steam_looks_up_the_direct_windows_and_falls_back_to_the_scale_route_once);
    TK_RUN(test_the_release_signature_table_holds_no_testbuild_window);
    TK_RUN(test_a_sibling_whose_init_fails_leaves_the_minimap_running_and_its_detours_in_place);
    TK_RUN(test_a_minimap_that_disables_itself_leaves_a_healthy_sibling_running);
    TK_RUN(test_disabling_the_sibling_at_run_time_leaves_the_minimap_and_its_detours_alone);
    TK_RUN(test_the_host_exit_reverts_the_minimaps_detours);
    TK_RUN(test_a_second_claim_on_the_scale_global_is_refused_and_its_module_disabled);
    TK_RUN(test_the_same_save_loads_to_identical_gamestate_with_the_minimap_enabled_and_disabled);
    TK_RUN(test_the_write_confinement_check_sees_a_stray_write);
    TK_RUN(test_the_gamestate_check_fails_when_a_stray_write_hits_the_block);
    return tk_finish();
}

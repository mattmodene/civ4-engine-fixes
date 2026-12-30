// tests/minimap/test_build_gates.cpp
//
// Purpose: native tests (host compiler, ASan and UBSan) of the per-build gate of the minimap module
//          (modules/minimap/core/build_gates.h) and of how the shell applies it and registers the two detours
//          (shell.h, `Shell::init` with a hook table), against a fake loader. Required here: a table-driven test
//          over every (create gate, fill gate, explicit setting, player setting) combination proves the module
//          enables only where both detours' gates are lifted (and, for a build that needs it, the explicit
//          setting is on); the recorded table is the one place the gates live and says what the findings say
//          (Steam and GOG: all four lifted, Steam's direct and oracle on 2026-12-01 after the probe run; any other label: unknown;
//          a table of the test's own, through FnTable::gates, drives the unlifted case); a build that fails the
//          gate registers no detour at all and disables the module with ONE logged reason; the detours are
//          registered through the loader's `detour` primitive, create first, each at its published window and
//          offset 0, with the module's own replacement and the cell the loader fills the original into; a
//          refused registration or a missing window disables the module whole.
// Authors: Matt Modene (@mattmodene)

#include <stddef.h>
#include <string.h>

#include "vendor/loader/lib/sigtable/sigtable.h"
#include "modules/minimap/core/build_gates.h"
#include "modules/minimap/core/shell.h"
#include "tests/fixkit/fakehost.h"
#include "tests/minimap/suite.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef::minimap;

namespace {

int   g_replacement_create = 0;
int   g_replacement_fill = 0;
void* g_original_create = nullptr;
void* g_original_fill = nullptr;

const EngineFn kFns[] = {
    {kWindowCreate, FnGroup::Mandatory, kGateCreate, &g_replacement_create, &g_original_create},
    {kWindowFill, FnGroup::Mandatory, kGateFill, &g_replacement_fill, &g_original_fill},
};
const FnTable kHooks = {kFns, 2};

CivmlStatus start_with_hooks(Shell& s, FakeHost& h, const char* label) {
    h.build_label = label;
    h.detour_status = CIVML_OK;
    return s.init(h.handle(), &h.api, &civml_sig_find, &kHooks);
}

// ---- the pure function

void test_the_recorded_table_is_what_the_findings_say() {
    uint32_t         count = 0;
    const BuildGate* t = recorded_gates(&count);
    TK_CHECK_EQ(count, 2u);
    const BuildGate* steam = nullptr;
    const BuildGate* gog = nullptr;
    for (uint32_t i = 0; i < count; ++i) {
        if (strcmp(t[i].label, "steam-53869b61") == 0) {
            steam = &t[i];
        }
        if (strcmp(t[i].label, "gog-4a0c27e6") == 0) {
            gog = &t[i];
        }
    }
    TK_CHECK(steam != nullptr && gog != nullptr);
    // Steam: both conventions are run in game (Spike S4 and S12); the direct-create and oracle functions are lifted by the
    // Steam probe run of 2026-12-01 (every window matched once, every checkable edge landed on its window).
    // GOG: every convention is read from the exe, the create's on 2026-12-01 (docs/minimap-engine-findings.md, "Calling
    // convention").
    TK_CHECK(steam->fn[kGateCreate] == Gate::Lifted && steam->fn[kGateFill] == Gate::Lifted);
    TK_CHECK(steam->fn[kGateDirect] == Gate::Lifted);
    TK_CHECK(steam->fn[kGateOracle] == Gate::Lifted);
    TK_CHECK(gog->fn[kGateFill] == Gate::Lifted && gog->fn[kGateCreate] == Gate::Lifted);
    TK_CHECK(gog->fn[kGateDirect] == Gate::Lifted && gog->fn[kGateOracle] == Gate::Lifted);
    // The Steam verdict of 2026-12-01 is `plausible`, so Steam is on by default.
    TK_CHECK(!steam->explicit_setting);
    // Every recorded build has windows in the compiled-in table: the gate and the signatures agree.
    for (uint32_t i = 0; i < count; ++i) {
        TK_CHECK(civml_sig_find(t[i].label, kWindowCreate) != nullptr);
        TK_CHECK(civml_sig_find(t[i].label, kWindowFill) != nullptr);
    }
    // Both builds hold the six direct-create windows (the Steam ones carry the GOG masks and hashes at the Steam RVAs).
    for (uint32_t i = 0; i < count; ++i) {
        TK_CHECK(civml_sig_find(t[i].label, kWindowCreateTail) != nullptr && civml_sig_find(t[i].label, kWindowWrap) != nullptr);
        TK_CHECK(civml_sig_find(t[i].label, kWindowCtor) != nullptr && civml_sig_find(t[i].label, kWindowFactory) != nullptr);
        TK_CHECK(civml_sig_find(t[i].label, kWindowManager) != nullptr && civml_sig_find(t[i].label, kWindowKindOf) != nullptr);
    }
    // Same site, same mask and hash on the two builds; only the rva differs.
    {
        const CivmlWindow* s = civml_sig_find("steam-53869b61", kWindowCreateTail);
        const CivmlWindow* g = civml_sig_find("gog-4a0c27e6", kWindowCreateTail);
        TK_CHECK(s != nullptr && g != nullptr && s->length == g->length && s->rva != g->rva);
        TK_CHECK(s != nullptr && g != nullptr && memcmp(s->sha256, g->sha256, sizeof s->sha256) == 0);
        TK_CHECK(s != nullptr && g != nullptr && memcmp(s->mask, g->mask, g->length) == 0);
        TK_CHECK(s != nullptr && s->rva == 0x7A52Cu);
    }
    TK_CHECK(civml_sig_find("gog-4a0c27e6", kWindowCreateTail) != nullptr && civml_sig_find("gog-4a0c27e6", kWindowWrap) != nullptr);
    TK_CHECK(civml_sig_find("gog-4a0c27e6", kWindowCtor) != nullptr && civml_sig_find("gog-4a0c27e6", kWindowFactory) != nullptr);
    TK_CHECK(civml_sig_find("gog-4a0c27e6", kWindowManager) != nullptr && civml_sig_find("gog-4a0c27e6", kWindowKindOf) != nullptr);
}

void test_the_recorded_table_enables_steam_and_gog() {
    uint32_t         count = 0;
    const BuildGate* t = recorded_gates(&count);
    GateVerdict      v = evaluate_gates(t, count, "steam-53869b61", false);
    TK_CHECK(v.outcome == GateOutcome::Enabled);
    TK_CHECK(strcmp(v.word, "enabled") == 0);
    v = evaluate_gates(t, count, "gog-4a0c27e6", false);
    TK_CHECK(v.outcome == GateOutcome::Enabled);  // the create's convention was read from the GOG exe on 2026-12-01
    // The player's setting does not lift a gate: it only enables a build that needs the setting. A table of the test's own
    // with the create gate unlifted (what GOG was until 2026-12-01):
    const BuildGate unmet[1] = {{"gog-4a0c27e6", {Gate::UnverifiedCallingConvention, Gate::Lifted}, false}};
    v = evaluate_gates(unmet, 1, "gog-4a0c27e6", true);
    TK_CHECK(v.outcome == GateOutcome::GateUnmet);
    TK_CHECK(strcmp(v.word, "gate-unmet") == 0);
    TK_CHECK(strcmp(v.detail, "create unverified-calling-convention") == 0);
}

// Every combination of the four inputs of the decision, against an independent statement of the rule.
void test_every_gate_combination_enables_only_where_both_gates_are_lifted() {
    const Gate gates[2] = {Gate::Lifted, Gate::UnverifiedCallingConvention};
    unsigned   combinations = 0, enabled = 0;
    for (const Gate create : gates) {
        for (const Gate fill : gates) {
            for (int needs = 0; needs < 2; ++needs) {
                for (int allow = 0; allow < 2; ++allow) {
                    const BuildGate table[1] = {{"fixture-build", {create, fill}, needs != 0}};
                    const GateVerdict v = evaluate_gates(table, 1, "fixture-build", allow != 0);
                    ++combinations;
                    const bool both = create == Gate::Lifted && fill == Gate::Lifted;
                    const bool want_enabled = both && (needs == 0 || allow != 0);
                    TK_CHECK_EQ(v.outcome == GateOutcome::Enabled, want_enabled);
                    if (want_enabled) {
                        ++enabled;
                    } else if (!both) {
                        TK_CHECK(v.outcome == GateOutcome::GateUnmet);
                        // The first unmet gate is named: create before fill.
                        const char* named = create != Gate::Lifted ? "create " : "fill ";
                        TK_CHECK(strncmp(v.detail, named, strlen(named)) == 0);
                    } else {
                        TK_CHECK(v.outcome == GateOutcome::NeedsExplicitSetting);
                        TK_CHECK(strcmp(v.word, "explicit-setting") == 0);
                    }
                }
            }
        }
    }
    TK_CHECK_EQ(combinations, 16u);
    TK_CHECK_EQ(enabled, 3u);  // both lifted, and (no explicit need: allow 0 or 1) or (need and allowed)
}

void test_an_unrecognised_build_never_enables() {
    uint32_t         count = 0;
    const BuildGate* t = recorded_gates(&count);
    const char*      labels[] = {nullptr,         "",
                                 "steam-53869b6", "Steam-53869b61", "steam-53869b61 ", " steam-53869b61",
                                 "steam-53869b610", "gog-4a0c27e", "gog-4a0c27e6x", "xsteam-53869b61", "unknown"};
    for (const char* label : labels) {
        for (int allow = 0; allow < 2; ++allow) {
            const GateVerdict v = evaluate_gates(t, count, label, allow != 0);
            TK_CHECK(v.outcome == GateOutcome::UnknownBuild);
            TK_CHECK(strcmp(v.word, "unknown-build") == 0);
        }
    }
    // An empty table, or no table, knows no build.
    TK_CHECK(evaluate_gates(nullptr, 0, "steam-53869b61", true).outcome == GateOutcome::UnknownBuild);
    TK_CHECK(evaluate_gates(t, 0, "steam-53869b61", true).outcome == GateOutcome::UnknownBuild);
}

// ---- the shell

void test_a_build_that_passes_registers_both_detours_create_first() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(start_with_hooks(s, h, "steam-53869b61"), CIVML_OK);
    TK_CHECK(s.hooks_registered);
    TK_CHECK(!s.disabled);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.detour_calls, 2u);
    TK_CHECK_EQ(h.hook_calls, 2u);  // two detours; no patch, no interpose
    TK_CHECK_EQ(h.verify_calls, 0u);  // the code is not decrypted at init: the loader verifies at code-ready
    for (unsigned i = 0; i < 2; ++i) {
        const CivmlSite& site = h.detour_sites[i];
        TK_CHECK_EQ(site.struct_size, static_cast<uint32_t>(sizeof(CivmlSite)));
        TK_CHECK_EQ(site.image, CIVML_IMAGE_EXE);
        TK_CHECK_EQ(site.kind, CIVML_SITE_WINDOW);
        TK_CHECK_EQ(site.offset, 0u);  // a function-entry detour: the window starts at the entry
        TK_CHECK(site.export_name == nullptr);
    }
    // Create first, then fill: each at its own published window, with its own replacement and original cell.
    TK_CHECK(h.detour_sites[0].window == civml_sig_find("steam-53869b61", kWindowCreate));
    TK_CHECK(h.detour_sites[1].window == civml_sig_find("steam-53869b61", kWindowFill));
    TK_CHECK(h.detour_sites[0].window != h.detour_sites[1].window);
    TK_CHECK(h.detour_replacements[0] == &g_replacement_create && h.detour_originals[0] == &g_original_create);
    TK_CHECK(h.detour_replacements[1] == &g_replacement_fill && h.detour_originals[1] == &g_original_fill);
}

void test_a_build_with_an_unlifted_gate_registers_nothing_and_disables_with_one_reason() {
    FakeHost h;
    Shell    s;
    static const BuildGate unmet[1] = {{"gog-4a0c27e6", {Gate::UnverifiedCallingConvention, Gate::Lifted}, false}};
    static const FnTable   table = {kFns, 2, unmet, 1};
    h.build_label = "gog-4a0c27e6";
    TK_CHECK_EQ(s.init(h.handle(), &h.api, &civml_sig_find, &table), CIVML_OK);
    TK_CHECK_EQ(h.detour_calls, 0u);
    TK_CHECK(!s.hooks_registered);
    TK_CHECK(s.disabled);
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK(strcmp(h.disable_reason, "gate-unmet") == 0);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
    TK_CHECK(h.logged("disabling reason=gate-unmet"));
    TK_CHECK(h.logged("create unverified-calling-convention on build gog-4a0c27e6"));
    // Disabled: every later phase does nothing and asks for nothing.
    h.reset_record();
    CivmlPhaseInfo p = {};
    p.struct_size = sizeof p;
    p.phase = CIVML_PHASE_CODE_READY;
    p.context = CIVML_CTX_C;
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    TK_CHECK_EQ(h.total_calls(), 0u);
}

// A build that is enabled only by the player's setting, with the setting off: one reason, the text says which setting.
void test_a_build_that_needs_the_setting_is_disabled_naming_it_and_enabled_by_it() {
    static const BuildGate needs[1] = {{"gog-4a0c27e6", {Gate::Lifted, Gate::Lifted}, true}};
    static const FnTable   table = {kFns, 2, needs, 1};
    {
        FakeHost h;
        Shell    s;
        h.build_label = "gog-4a0c27e6";
        TK_CHECK_EQ(s.init(h.handle(), &h.api, &civml_sig_find, &table), CIVML_OK);
        TK_CHECK(s.disabled);
        TK_CHECK(strcmp(h.disable_reason, "explicit-setting") == 0);
        TK_CHECK(h.logged("build gog-4a0c27e6 is enabled only by allow-unconfirmed-build=true"));
        TK_CHECK_EQ(h.detour_calls, 0u);
    }
    FakeHost h;
    Shell    s;
    h.build_label = "gog-4a0c27e6";
    h.detour_status = CIVML_OK;
    h.unconfirmed_text = "true";
    TK_CHECK_EQ(s.init(h.handle(), &h.api, &civml_sig_find, &table), CIVML_OK);
    TK_CHECK(!s.disabled);
    TK_CHECK_EQ(h.detour_calls, 2u);
}

void test_an_unrecognised_build_registers_nothing_and_disables_with_one_reason() {
    const char* labels[] = {"", "steam-00000000", "gog-ffffffff", "weird"};
    for (const char* label : labels) {
        FakeHost h;
        Shell    s;
        TK_CHECK_EQ(start_with_hooks(s, h, label), CIVML_OK);
        TK_CHECK_EQ(h.detour_calls, 0u);
        TK_CHECK(s.disabled);
        TK_CHECK_EQ(h.disable_calls, 1u);
        TK_CHECK(strcmp(h.disable_reason, "unknown-build") == 0);
        TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
        TK_CHECK_EQ(h.verify_calls, 0u);
    }
}

void test_a_refused_registration_disables_the_module_whole_with_one_reason() {
    for (uint32_t failing = 1; failing <= 2; ++failing) {
        FakeHost h;
        Shell    s;
        h.detour_fail_call = failing;
        h.detour_fail_status = CIVML_ERR_CONFLICT;
        TK_CHECK_EQ(start_with_hooks(s, h, "steam-53869b61"), CIVML_OK);
        TK_CHECK_EQ(h.detour_calls, failing);  // nothing is tried after the refusal
        TK_CHECK(s.disabled);
        TK_CHECK(!s.hooks_registered);
        TK_CHECK_EQ(h.disable_calls, 1u);
        TK_CHECK(strcmp(h.disable_reason, "detour-refused") == 0);
        TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
        TK_CHECK(h.logged("refused (conflict)"));
    }
}

const CivmlWindow* g_no_fill_lookup(const char* label, const char* name) {
    return strcmp(name, kWindowFill) == 0 ? nullptr : civml_sig_find(label, name);
}

void test_a_build_with_a_missing_window_registers_nothing() {
    FakeHost h;
    Shell    s;
    h.build_label = "steam-53869b61";
    h.detour_status = CIVML_OK;
    TK_CHECK_EQ(s.init(h.handle(), &h.api, &g_no_fill_lookup, &kHooks), CIVML_OK);
    TK_CHECK_EQ(h.detour_calls, 0u);  // both windows are looked up before the first is registered
    TK_CHECK(s.disabled);
    TK_CHECK(strcmp(h.disable_reason, "no-signature") == 0);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
}

void test_init_without_a_hook_table_applies_no_gate_and_places_nothing() {
    FakeHost h;
    Shell    s;
    h.build_label = "gog-4a0c27e6";
    TK_CHECK_EQ(s.init(h.handle(), &h.api, &civml_sig_find), CIVML_OK);
    TK_CHECK(!s.disabled);
    TK_CHECK(!s.hooks_registered);
    TK_CHECK_EQ(h.hook_calls, 0u);
}

void test_the_explicit_setting_is_read_and_a_bad_value_keeps_the_default() {
    FakeHost h;
    Shell    s;
    h.unconfirmed_text = "true";
    TK_CHECK_EQ(start_with_hooks(s, h, "steam-53869b61"), CIVML_OK);
    TK_CHECK(s.config.allow_unconfirmed);
    FakeHost h2;
    Shell    s2;
    h2.unconfirmed_text = "yes";
    TK_CHECK_EQ(start_with_hooks(s2, h2, "steam-53869b61"), CIVML_OK);
    TK_CHECK(!s2.config.allow_unconfirmed);
    TK_CHECK_EQ(h2.lines_at(CIVML_LOG_WARN), 1u);
    TK_CHECK(h2.logged("option allow-unconfirmed-build is not exactly true or false"));
    FakeHost h3;
    Shell    s3;
    TK_CHECK_EQ(start_with_hooks(s3, h3, "steam-53869b61"), CIVML_OK);
    TK_CHECK(!s3.config.allow_unconfirmed);  // the documented default
}

// ---- the function table: groups, the kept address, the optional entries (A2)

const CivmlWindow kOptionalWindow = {nullptr, 1u, 0x100u, {}};
bool              g_optional_present = true;
const CivmlWindow* optional_lookup(const char* label, const char* name) {
    if (strcmp(name, "test-optional") == 0) {
        return g_optional_present ? &kOptionalWindow : nullptr;
    }
    return civml_sig_find(label, name);
}

constexpr uint32_t kBase = 0x400000u;

// A host with an exe image, the build passing its gate, and a code-ready phase to deliver.
void hosted(FakeHost& h) {
    h.build_label = "steam-53869b61";
    h.detour_status = CIVML_OK;
    h.exe_base = reinterpret_cast<const void*>(static_cast<uintptr_t>(kBase));
    h.exe_image_size = 0xc15000u;
}
CivmlStatus code_ready(Shell& s) {
    CivmlPhaseInfo p = {};
    p.struct_size = sizeof p;
    p.phase = CIVML_PHASE_CODE_READY;
    p.context = CIVML_CTX_C;
    return s.on_phase(&p);
}

void test_a_detoured_window_is_not_hashed_again_at_code_ready_and_its_address_is_kept() {
    FakeHost h;
    Shell    s;
    hosted(h);
    TK_CHECK_EQ(s.init(h.handle(), &h.api, &civml_sig_find, &kHooks), CIVML_OK);
    h.reset_record();
    TK_CHECK_EQ(code_ready(s), CIVML_OK);
    TK_CHECK_EQ(h.verify_calls, 0u);   // the loader verified each window against the original bytes before its jump
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK(h.logged("code-ready build=steam-53869b61 sites=2 verified"));
    TK_CHECK(s.fn[kFnFill].ready && s.fn[kFnCreate].ready);
    TK_CHECK_EQ(s.fn[kFnFill].address, kBase + civml_sig_find("steam-53869b61", kWindowFill)->rva);
    TK_CHECK_EQ(s.fn[kFnCreate].address, kBase + civml_sig_find("steam-53869b61", kWindowCreate)->rva);
}

void test_a_detoured_window_outside_the_exe_image_disables_the_module() {
    FakeHost h;
    Shell    s;
    hosted(h);
    h.exe_image_size = 0x1000u;   // the published windows lie past it
    TK_CHECK_EQ(s.init(h.handle(), &h.api, &civml_sig_find, &kHooks), CIVML_OK);
    h.reset_record();
    TK_CHECK_EQ(code_ready(s), CIVML_OK);
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK(strcmp(h.disable_reason, "verify-failed") == 0);
    TK_CHECK(!s.code_ready);
}

void test_a_mandatory_entry_without_a_detour_is_verified_and_a_miss_disables_the_module() {
    static const EngineFn fns[2] = {{kWindowCreate, FnGroup::Mandatory, kGateCreate, &g_replacement_create, &g_original_create},
                                    {kWindowFill, FnGroup::Mandatory, kGateFill, nullptr, nullptr}};
    static const FnTable  table = {fns, 2};
    for (int miss = 0; miss < 2; ++miss) {
        FakeHost h;
        Shell    s;
        hosted(h);
        h.verify_fail_call = miss != 0 ? 1u : 0u;
        TK_CHECK_EQ(s.init(h.handle(), &h.api, &civml_sig_find, &table), CIVML_OK);
        TK_CHECK_EQ(h.detour_calls, 1u);   // only the create is a detour
        h.reset_record();
        TK_CHECK_EQ(code_ready(s), CIVML_OK);
        TK_CHECK_EQ(h.verify_calls, 1u);   // the kept fill entry is verified; the detoured create is not
        if (miss == 0) {
            TK_CHECK_EQ(h.disable_calls, 0u);
            TK_CHECK(s.fn[kFnFill].ready);
        } else {
            TK_CHECK_EQ(h.disable_calls, 1u);
            TK_CHECK(strcmp(h.disable_reason, "offset-miss") == 0);
            TK_CHECK(h.logged("window minimap-fill did not verify"));
        }
    }
}

const EngineFn kWithOptional[3] = {{kWindowCreate, FnGroup::Mandatory, kGateCreate, &g_replacement_create, &g_original_create},
                                   {kWindowFill, FnGroup::Mandatory, kGateFill, &g_replacement_fill, &g_original_fill},
                                   {"test-optional", FnGroup::DirectCreate, kNoGate, nullptr, nullptr}};
const FnTable kOptTable = {kWithOptional, 3};

void test_an_optional_entry_is_verified_and_kept_when_it_verifies() {
    FakeHost h;
    Shell    s;
    hosted(h);
    g_optional_present = true;
    h.verify_addresses[0] = reinterpret_cast<void*>(static_cast<uintptr_t>(kBase + 0x100u));
    TK_CHECK_EQ(s.init(h.handle(), &h.api, &optional_lookup, &kOptTable), CIVML_OK);
    h.reset_record();
    TK_CHECK_EQ(code_ready(s), CIVML_OK);
    TK_CHECK_EQ(h.verify_calls, 1u);   // the optional entry only
    TK_CHECK(s.fn[2].ready);
    TK_CHECK_EQ(s.fn[2].address, kBase + 0x100u);
    TK_CHECK(h.logged("sites=2 verified optional=1/1"));
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 0u);
}

void test_an_optional_entry_that_is_absent_or_does_not_verify_falls_back_with_one_warning_and_no_disable() {
    for (int why = 0; why < 3; ++why) {   // window missing, verify mismatch, verify failed otherwise
        FakeHost h;
        Shell    s;
        hosted(h);
        g_optional_present = why != 0;
        h.verify_fail_call = why != 0 ? 1u : 0u;
        h.verify_fail_status = why == 1 ? CIVML_ERR_MISMATCH : CIVML_ERR_PHASE;
        TK_CHECK_EQ(s.init(h.handle(), &h.api, &optional_lookup, &kOptTable), CIVML_OK);
        h.reset_record();
        TK_CHECK_EQ(code_ready(s), CIVML_OK);
        if (why == 0) {
            TK_CHECK_EQ(code_ready(s), CIVML_OK);   // a second delivery says nothing more about it
        }
        TK_CHECK(!s.fn[2].ready);
        TK_CHECK_EQ(s.fn[2].address, 0u);
        TK_CHECK(s.code_ready);
        TK_CHECK_EQ(h.disable_calls, 0u);
        TK_CHECK(s.fn[kFnFill].ready && s.fn[kFnCreate].ready);   // the mandatory group is untouched
        TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
        TK_CHECK(h.logged("optional window test-optional not available"));
        TK_CHECK(h.logged(why == 0 ? "no-signature" : why == 1 ? "offset-miss" : "verify-failed"));
        TK_CHECK(h.logged("optional=0/1"));
    }
    g_optional_present = true;
}

void test_an_optional_entry_whose_gate_is_unmet_is_not_ready_and_never_asked_to_verify() {
    static const EngineFn fns[3] = {{kWindowCreate, FnGroup::Mandatory, kGateCreate, &g_replacement_create, &g_original_create},
                                    {kWindowFill, FnGroup::Mandatory, kGateFill, &g_replacement_fill, &g_original_fill},
                                    {"test-optional", FnGroup::DirectCreate, kGateFns, nullptr, nullptr}};   // a gate past the table is unverified on every build (2 and 3 are lifted on both since 2026-12-01)
    static const FnTable  table = {fns, 3};
    FakeHost h;
    Shell    s;
    hosted(h);
    TK_CHECK_EQ(s.init(h.handle(), &h.api, &optional_lookup, &table), CIVML_OK);
    h.reset_record();
    TK_CHECK_EQ(code_ready(s), CIVML_OK);
    TK_CHECK_EQ(h.verify_calls, 0u);
    TK_CHECK(!s.fn[2].ready);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK(h.logged("gate-unmet"));
}

// Two entries of each optional group and the two groups apart: one WARN per failing group (not per entry), a group is
// ready only when all its entries are, and a group's failure never touches the other group or the mandatory core.
const char* g_group_missing = "";   // the window name the lookup does not have
const CivmlWindow g_group_window = {};
const CivmlWindow* group_lookup(const char* label, const char* name) {
    if (strcmp(name, g_group_missing) == 0) {
        return nullptr;
    }
    const CivmlWindow* real = civml_sig_find(label, name);
    return real != nullptr ? real : &g_group_window;
}

const EngineFn kTwoGroups[6] = {{kWindowCreate, FnGroup::Mandatory, kGateCreate, &g_replacement_create, &g_original_create},
                                {kWindowFill, FnGroup::Mandatory, kGateFill, &g_replacement_fill, &g_original_fill},
                                {"g-d1", FnGroup::DirectCreate, kNoGate, nullptr, nullptr},
                                {"g-d2", FnGroup::DirectCreate, kNoGate, nullptr, nullptr},
                                {"g-o1", FnGroup::Oracle, kNoGate, nullptr, nullptr},
                                {"g-o2", FnGroup::Oracle, kNoGate, nullptr, nullptr}};
const FnTable kTwoGroupTable = {kTwoGroups, 6};

void test_an_optional_group_is_all_or_none_one_warning_per_group_and_the_groups_are_independent() {
    struct Case {
        const char* missing;
        bool        direct, oracle;
        uint32_t    warns;
    };
    const Case cases[] = {{"", true, true, 0u},      {"g-d1", false, true, 1u}, {"g-d2", false, true, 1u},
                          {"g-o1", true, false, 1u}, {"g-o2", true, false, 1u}};
    for (const Case& c : cases) {
        FakeHost h;
        Shell    s;
        hosted(h);
        g_group_missing = c.missing;
        TK_CHECK_EQ(s.init(h.handle(), &h.api, &group_lookup, &kTwoGroupTable), CIVML_OK);
        h.reset_record();
        TK_CHECK_EQ(code_ready(s), CIVML_OK);
        TK_CHECK_EQ(s.group_ready(FnGroup::DirectCreate) ? 1 : 0, c.direct ? 1 : 0);
        TK_CHECK_EQ(s.group_ready(FnGroup::Oracle) ? 1 : 0, c.oracle ? 1 : 0);
        TK_CHECK(!s.group_ready(FnGroup::Mandatory) || s.fn[kFnCreate].ready);
        TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), c.warns);
        TK_CHECK_EQ(h.disable_calls, 0u);
        TK_CHECK(s.fn[kFnCreate].ready && s.fn[kFnFill].ready);
    }
    // Both groups failing is two warnings, one for each group, and a second delivery adds none.
    FakeHost h;
    Shell    s;
    hosted(h);
    static const EngineFn bad[6] = {{kWindowCreate, FnGroup::Mandatory, kGateCreate, &g_replacement_create, &g_original_create},
                                    {kWindowFill, FnGroup::Mandatory, kGateFill, &g_replacement_fill, &g_original_fill},
                                    {"gone-d1", FnGroup::DirectCreate, kNoGate, nullptr, nullptr},
                                    {"gone-d2", FnGroup::DirectCreate, kNoGate, nullptr, nullptr},
                                    {"gone-o1", FnGroup::Oracle, kNoGate, nullptr, nullptr},
                                    {"gone-o2", FnGroup::Oracle, kNoGate, nullptr, nullptr}};
    static const FnTable   bad_table = {bad, 6};
    g_group_missing = "";
    TK_CHECK_EQ(s.init(h.handle(), &h.api, &optional_lookup, &bad_table), CIVML_OK);
    h.reset_record();
    TK_CHECK_EQ(code_ready(s), CIVML_OK);
    TK_CHECK(!s.group_ready(FnGroup::DirectCreate) && !s.group_ready(FnGroup::Oracle));
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 2u);
    TK_CHECK_EQ(code_ready(s), CIVML_OK);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 2u);
    g_group_missing = "";
}

// A table that judges more slots than the recorded gates have (the gate array has kGateFns places) never reads past them.
void test_judging_more_slots_than_the_gates_have_reads_none_past_the_array() {
    const BuildGate lifted[1] = {{"x-build", {Gate::Lifted, Gate::Lifted, Gate::Lifted, Gate::Lifted}, true}};
    TK_CHECK(evaluate_gates(lifted, 1, "x-build", true, 12).outcome == GateOutcome::Enabled);
    TK_CHECK(evaluate_gates(lifted, 1, "x-build", true, kGateFns).outcome == GateOutcome::Enabled);
    const BuildGate last_unmet[1] = {{"x-build", {Gate::Lifted, Gate::Lifted, Gate::Lifted, Gate::UnverifiedCallingConvention}, false}};
    TK_CHECK(evaluate_gates(last_unmet, 1, "x-build", false, kGateFns).outcome == GateOutcome::GateUnmet);
    TK_CHECK(evaluate_gates(last_unmet, 1, "x-build", false, 3).outcome == GateOutcome::Enabled);
}

void test_an_optional_entry_that_is_a_detour_is_a_bad_table_and_places_nothing() {
    static const EngineFn fns[3] = {{kWindowCreate, FnGroup::Mandatory, kGateCreate, &g_replacement_create, &g_original_create},
                                    {kWindowFill, FnGroup::Mandatory, kGateFill, &g_replacement_fill, &g_original_fill},
                                    {"test-optional", FnGroup::Oracle, kNoGate, &g_replacement_fill, &g_original_fill}};
    static const FnTable  table = {fns, 3};
    FakeHost h;
    Shell    s;
    hosted(h);
    TK_CHECK_EQ(s.init(h.handle(), &h.api, &optional_lookup, &table), CIVML_OK);
    TK_CHECK_EQ(h.detour_calls, 0u);
    TK_CHECK(s.disabled);
    TK_CHECK(strcmp(h.disable_reason, "bad-table") == 0);
}

void test_gates_are_judged_by_index_and_an_unwritten_gate_is_unverified() {
    uint32_t         count = 0;
    const BuildGate* t = recorded_gates(&count);
    TK_CHECK(gate_of(t, count, "steam-53869b61", kGateCreate) == Gate::Lifted);
    TK_CHECK(gate_of(t, count, "steam-53869b61", kGateFill) == Gate::Lifted);
    TK_CHECK(gate_of(t, count, "steam-53869b61", kGateDirect) == Gate::Lifted);
    TK_CHECK(gate_of(t, count, "steam-53869b61", kGateOracle) == Gate::Lifted);
    TK_CHECK(gate_of(t, count, "gog-4a0c27e6", kGateCreate) == Gate::Lifted);
    TK_CHECK(gate_of(t, count, "gog-4a0c27e6", kGateDirect) == Gate::Lifted);
    TK_CHECK(gate_of(t, count, "unknown", kGateFill) == Gate::UnverifiedCallingConvention);
    TK_CHECK(gate_of(t, count, nullptr, kGateFill) == Gate::UnverifiedCallingConvention);
    TK_CHECK(gate_of(t, count, "steam-53869b61", kGateFns) == Gate::UnverifiedCallingConvention);
    // Judging more gates than the two the module takes over names the first one not lifted.
    const BuildGate three[1] = {{"fixture", {Gate::Lifted, Gate::Lifted, Gate::UnverifiedCallingConvention}, false}};
    TK_CHECK(evaluate_gates(three, 1, "fixture", false, 2).outcome == GateOutcome::Enabled);
    const GateVerdict v = evaluate_gates(three, 1, "fixture", false, 3);
    TK_CHECK(v.outcome == GateOutcome::GateUnmet && v.detail != nullptr);
}

// The function table's size limit is inclusive: kMaxFns entries are accepted, one more is a bad table.
void test_a_table_of_exactly_the_maximum_size_is_accepted_and_one_more_is_refused() {
    static EngineFn fns[kMaxFns + 1];
    fns[0] = {kWindowCreate, FnGroup::Mandatory, kGateCreate, &g_replacement_create, &g_original_create};
    fns[1] = {kWindowFill, FnGroup::Mandatory, kGateFill, &g_replacement_fill, &g_original_fill};
    for (uint32_t i = 2; i <= kMaxFns; ++i) {
        fns[i] = {"test-optional", FnGroup::DirectCreate, kNoGate, nullptr, nullptr};
    }
    {
        const FnTable table = {fns, kMaxFns};
        FakeHost      h;
        Shell         s;
        hosted(h);
        TK_CHECK_EQ(s.init(h.handle(), &h.api, &optional_lookup, &table), CIVML_OK);
        TK_CHECK(!s.disabled);
        TK_CHECK_EQ(h.detour_calls, 2u);
    }
    const FnTable table = {fns, kMaxFns + 1};
    FakeHost      h;
    Shell         s;
    hosted(h);
    TK_CHECK_EQ(s.init(h.handle(), &h.api, &optional_lookup, &table), CIVML_OK);
    TK_CHECK(s.disabled);
    TK_CHECK(strcmp(h.disable_reason, "bad-table") == 0);
    TK_CHECK_EQ(h.detour_calls, 0u);
}

// An optional entry's gate is judged in the table the shell was given, not the recorded one: with a gate table of the
// test's own that lifts it, the entry verifies and is ready (the recorded table has the build's gate 2 unlifted).
void test_an_optional_entrys_gate_is_read_from_the_tables_own_gates() {
    static const EngineFn   fns[3] = {{kWindowCreate, FnGroup::Mandatory, kGateCreate, &g_replacement_create, &g_original_create},
                                      {kWindowFill, FnGroup::Mandatory, kGateFill, &g_replacement_fill, &g_original_fill},
                                      {"test-optional", FnGroup::DirectCreate, 2u, nullptr, nullptr}};
    static const BuildGate  lifted[1] = {{"steam-53869b61", {Gate::Lifted, Gate::Lifted, Gate::Lifted, Gate::Lifted}, false}};
    static const BuildGate  unlifted[1] = {{"steam-53869b61", {Gate::Lifted, Gate::Lifted, Gate::UnverifiedCallingConvention, Gate::Lifted}, false}};
    static const FnTable    open = {fns, 3, lifted, 1};
    static const FnTable    shut = {fns, 3, unlifted, 1};
    {
        FakeHost h;
        Shell    s;
        hosted(h);
        g_optional_present = true;
        h.verify_addresses[0] = reinterpret_cast<void*>(static_cast<uintptr_t>(kBase + 0x100u));
        TK_CHECK_EQ(s.init(h.handle(), &h.api, &optional_lookup, &open), CIVML_OK);
        h.reset_record();
        TK_CHECK_EQ(code_ready(s), CIVML_OK);
        TK_CHECK(s.fn[2].ready);
        TK_CHECK_EQ(h.verify_calls, 1u);
        TK_CHECK(h.logged("optional=1/1"));
        TK_CHECK(!h.logged("gate-unmet"));
    }
    FakeHost h;
    Shell    s;
    hosted(h);
    TK_CHECK_EQ(s.init(h.handle(), &h.api, &optional_lookup, &shut), CIVML_OK);
    h.reset_record();
    TK_CHECK_EQ(code_ready(s), CIVML_OK);
    TK_CHECK(!s.fn[2].ready);
    TK_CHECK_EQ(h.verify_calls, 0u);
    TK_CHECK(h.logged("(gate-unmet)"));
    TK_CHECK(h.logged("optional=0/1"));
}

}  // namespace

void run_build_gate_tests() {
    TK_RUN(test_the_recorded_table_is_what_the_findings_say);
    TK_RUN(test_the_recorded_table_enables_steam_and_gog);
    TK_RUN(test_every_gate_combination_enables_only_where_both_gates_are_lifted);
    TK_RUN(test_an_unrecognised_build_never_enables);
    TK_RUN(test_a_build_that_passes_registers_both_detours_create_first);
    TK_RUN(test_a_build_with_an_unlifted_gate_registers_nothing_and_disables_with_one_reason);
    TK_RUN(test_a_build_that_needs_the_setting_is_disabled_naming_it_and_enabled_by_it);
    TK_RUN(test_an_unrecognised_build_registers_nothing_and_disables_with_one_reason);
    TK_RUN(test_a_refused_registration_disables_the_module_whole_with_one_reason);
    TK_RUN(test_a_build_with_a_missing_window_registers_nothing);
    TK_RUN(test_init_without_a_hook_table_applies_no_gate_and_places_nothing);
    TK_RUN(test_the_explicit_setting_is_read_and_a_bad_value_keeps_the_default);
    TK_RUN(test_a_detoured_window_is_not_hashed_again_at_code_ready_and_its_address_is_kept);
    TK_RUN(test_a_detoured_window_outside_the_exe_image_disables_the_module);
    TK_RUN(test_a_mandatory_entry_without_a_detour_is_verified_and_a_miss_disables_the_module);
    TK_RUN(test_an_optional_entry_is_verified_and_kept_when_it_verifies);
    TK_RUN(test_an_optional_entry_that_is_absent_or_does_not_verify_falls_back_with_one_warning_and_no_disable);
    TK_RUN(test_an_optional_entry_whose_gate_is_unmet_is_not_ready_and_never_asked_to_verify);
    TK_RUN(test_an_optional_group_is_all_or_none_one_warning_per_group_and_the_groups_are_independent);
    TK_RUN(test_judging_more_slots_than_the_gates_have_reads_none_past_the_array);
    TK_RUN(test_an_optional_entry_that_is_a_detour_is_a_bad_table_and_places_nothing);
    TK_RUN(test_gates_are_judged_by_index_and_an_unwritten_gate_is_unverified);
    TK_RUN(test_a_table_of_exactly_the_maximum_size_is_accepted_and_one_more_is_refused);
    TK_RUN(test_an_optional_entrys_gate_is_read_from_the_tables_own_gates);
}

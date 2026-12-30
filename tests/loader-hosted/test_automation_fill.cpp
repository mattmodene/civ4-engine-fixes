// tests/loader-hosted/test_automation_fill.cpp
//
// Purpose: the agent-automation module's direct-fill locate (modules/automation/core/direct_fill.h) run THROUGH THE LOADER'S OWN
//          MODULE HOST (civ4-mod-loader core/modhost.cpp: real phases, real tick, real `site_verify` and real masked SHA-256), with
//          windows that DO match: the live-run fix of 2026-12-14. The first build located from the tick, where the loader refuses
//          every `site_verify` (CIVML_ERR_PHASE), so on Steam both windows were `matches=0`; the loader-hosted test of that build
//          used the real GOG windows over a synthetic exe that can never match, so a refusal and a miss looked the same. Here the
//          module's signature lookup is the test's own seam, and each window is built from the module's REAL committed mask (the
//          generated table's `civml_sig_table`, linked) and a hash over a synthetic REFERENCE copy of each routine (generator
//          bytes, no byte of any game image). A copy is planted in the synthetic exe's `.text` with EVERY wildcarded operand
//          different from the reference (another build's global address and call targets). What is proved:
//          - the module locates both routines from its `code-ready` phase handler, by scan (`by=scan matches=1` at the planted
//            16-aligned rvas), with the loader answering, before any tick;
//          - a command then only reads the answer: the command's guard reads the planted global operand (an address inside the
//            synthetic image whose word is zero) and refuses `not-in-game`, so nothing is called; no second locate;
//          - on a build whose table holds the window at the planted rva, it is verified there (`by=table`);
//          - two aligned copies are `window-ambiguous` (matches=2); a copy with one unmasked byte changed is `window-missing`;
//          - the loader contract the defect came from: the same `site_verify` asked as from a tick (the entry flag held, no
//            loader callback running) is CIVML_ERR_PHASE.
//          Built only by `make test-loader-hosted` (mk/loader-hosted.mk), as its own binary: module exports have one set of names
//          per binary, and the lookup seam replaces vendor/loader/lib/sigtable/sigtable.cpp.
// Authors: Matt Modene (@mattmodene)

#include <stdio.h>
#include <string.h>

#include "fake_python.h"
#include "host_fixture.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "modules/automation/core/direct_fill.h"

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);

namespace {

using namespace civ4ml;
using namespace hostfx;
namespace aut = civ4cef::automation;

constexpr uint32_t kFirstTick = 100000;
constexpr uint32_t kLightRva = 0x1040;     // 16-aligned places in the synthetic `.text` (0x1000..0x1200), clear of the
constexpr uint32_t kRebuildRva = 0x1080;   // fixture's detour prologue at 0x1100 and its thunk at 0x1180
constexpr uint32_t kSecondRebuildRva = 0x10C0;
constexpr uint32_t kGlobalRva = 0x3500;    // the planted global: inside the synthetic image, its word zero (no terrain)

struct TestWindow {
    uint8_t     reference[64];   // the synthetic reference copy the hash is over (its operands are the "reference build's")
    CivmlWindow table;           // the window as the reference build's table has it: real mask, hash, the GOG rva as a hint
    CivmlWindow here;            // the same window carrying a planted rva (a build whose table holds it)
};
TestWindow  g_w[2];
const char* g_table_label = nullptr;   // the label whose table holds `here` (null: no build has its own window)

const CivmlSigEntry* real_entry(const char* name) {
    for (const CivmlSigEntry* e = civml_sig_table; e->build_label != nullptr; ++e) {
        if (strcmp(e->name, name) == 0) {
            return e;
        }
    }
    return nullptr;
}

}  // namespace

// The module's signature lookup seam (vendor/loader/lib/sigtable): the reference build's windows, and `here` for the test's table label.
extern "C" const CivmlWindow* civml_sig_find(const char* label, const char* name) {
    const int k = strcmp(name, aut::kWindowFillLight) == 0 ? 0 : strcmp(name, aut::kWindowFillRebuild) == 0 ? 1 : -1;
    if (k < 0) {
        return nullptr;
    }
    if (strcmp(label, aut::kReferenceBuild) == 0) {
        return &g_w[k].table;
    }
    if (g_table_label != nullptr && strcmp(label, g_table_label) == 0) {
        return &g_w[k].here;
    }
    return nullptr;
}

namespace {

uint32_t g_lcg = 1;
uint8_t  noise() {
    g_lcg = g_lcg * 1103515245u + 12345u;
    return static_cast<uint8_t>(g_lcg >> 16);
}

// The two windows: the real masks and lengths, a synthetic reference copy, its masked hash.
void build_windows() {
    const char* names[2] = {aut::kWindowFillLight, aut::kWindowFillRebuild};
    g_lcg = 0xC1F4;
    for (uint32_t k = 0; k < 2; ++k) {
        const CivmlSigEntry* e = real_entry(names[k]);
        TK_CHECK(e != nullptr);
        if (e == nullptr) {
            return;
        }
        TK_CHECK(e->window.length <= sizeof g_w[k].reference);
        for (uint32_t i = 0; i < sizeof g_w[k].reference; ++i) {
            g_w[k].reference[i] = noise();
        }
        g_w[k].table = e->window;   // mask, length and the reference build's rva (outside the synthetic image: a hint only)
        civml_sig_hash_masked(g_w[k].reference, e->window.mask, e->window.length, g_w[k].table.sha256);
        g_w[k].here = g_w[k].table;
    }
}

// A copy of routine `k` at `rva` of the synthetic exe: every unmasked byte the reference's, every wildcarded byte different
// from it, and the global operand (+1, a wildcard run in both windows) the planted global's address. That address changes with
// where the arena is mapped and the guard reads it, so it is planted as it is and the REFERENCE operand is made to differ from
// it: those bytes are wildcarded, so the window's hash does not cover them.
void plant(uint32_t k, uint32_t rva) {
    const CivmlWindow& w = g_w[k].table;
    uint8_t* at = &g_arena->exe.bytes[rva];
    for (uint32_t i = 0; i < w.length; ++i) {
        at[i] = w.mask[i] != 0 ? g_w[k].reference[i] : static_cast<uint8_t>(g_w[k].reference[i] ^ 0xA5u);
    }
    const uint32_t global = a32(&g_arena->exe.bytes[kGlobalRva]);
    memcpy(at + aut::kGlobalOperandOffset, &global, sizeof global);
    for (uint32_t i = aut::kGlobalOperandOffset; i < aut::kGlobalOperandOffset + sizeof global; ++i) {
        TK_CHECK_EQ(w.mask[i], 0u);
        g_w[k].reference[i] = static_cast<uint8_t>(at[i] ^ 0xFFu);
    }
}

struct Case {
    const char* label = "";          // the exe build label the host reports
    bool        ambiguous = false;   // a second rebuild copy, aligned
    bool        corrupt = false;     // one unmasked byte of the light copy changed
};

Host* start(const Case& c) {
    Host* h = fresh_host(parse_config("[automation]\nenabled=true\n"));
    reset_fakes();
    fakepy::reset();
    fakepy::g_py.session = 1;
    h->env.python_lookup = fakepy::lookup;
    h->env.exe_build_label = c.label;
    h->mod.present = true;
    strncpy(h->mod.path, "Assets\\CvGameCoreDLL.dll", sizeof h->mod.path - 1);
    build_windows();
    plant(0, kLightRva);
    plant(1, kRebuildRva);
    if (c.ambiguous) {
        plant(1, kSecondRebuildRva);
    }
    if (c.corrupt) {
        uint32_t i = 0;
        while (g_w[0].table.mask[i] == 0) {
            ++i;
        }
        g_arena->exe.bytes[kLightRva + i] ^= 1u;
    }
    g_table_label = c.label[0] != '\0' ? c.label : nullptr;
    g_w[0].here.rva = kLightRva;
    g_w[1].here.rva = kRebuildRva;
    HostModuleExports e = {module_describe, module_init, module_on_phase, module_shutdown};
    TK_CHECK(host_add_module(h, e, "automation.dll") == CIVML_OK);
    host_start(h);   // the fixture's code-ready probe: delivered here (the module has no exe window registered)
    TK_CHECK(engine_phase_delivered(&h->engine, CIVML_PHASE_CODE_READY));
    TK_CHECK(host_python_returned(h));
    return h;
}

void dump_on(bool failed) {
    if (failed) {
        fprintf(stderr, "  log:\n%s", g_log);
    }
}

void test_both_routines_are_located_by_scan_at_code_ready_with_every_operand_different() {
    Host* h = start(Case());
    const bool ok = log_has("automation: window name=automation-fill-light located by=scan matches=1 rva=0x00001040") &&
                    log_has("automation: window name=automation-fill-rebuild located by=scan matches=1 rva=0x00001080");
    dump_on(!ok);
    TK_CHECK(ok);
    TK_CHECK(!log_has("refused="));
    TK_CHECK(!log_has("automation: accepted"));   // located before any command
    TK_CHECK_EQ(host_running(h), 1u);
}

void test_a_command_then_only_reads_the_answer_and_its_guard_refuses_at_the_menu() {
    Host* h = start(Case());
    fakepy::g_py.next_result = 5;   // fill-light
    host_tick(h, kFirstTick, true);
    const bool ok = log_has("automation: command=fill-light seq=1 result=not-in-game");
    dump_on(!ok);
    TK_CHECK(ok);   // located, global inside the image, its object null: no call
    TK_CHECK_EQ(log_count("automation: window name=automation-fill-light"), 1u);   // no locate from the tick
    TK_CHECK(!log_has("reason=not-scanned"));
    TK_CHECK_EQ(log_count("module=automation disabled"), 0u);
    TK_CHECK_EQ(host_running(h), 1u);
}

void test_a_build_whose_table_holds_the_window_verifies_it_at_its_rva() {
    Case c;
    c.label = "gog-test";
    start(c);
    TK_CHECK(log_has("automation: window name=automation-fill-light located by=table matches=1 rva=0x00001040"));
    TK_CHECK(log_has("automation: window name=automation-fill-rebuild located by=table matches=1 rva=0x00001080"));
}

void test_two_aligned_copies_are_ambiguous_and_a_changed_unmasked_byte_is_missing() {
    Case c;
    c.ambiguous = true;
    c.corrupt = true;
    Host* h = start(c);
    TK_CHECK(log_has("automation: window name=automation-fill-rebuild not-located by=scan matches=2"));
    TK_CHECK(log_has("automation: window name=automation-fill-light not-located by=scan matches=0 stride=16 asked="));
    TK_CHECK(!log_has("refused="));
    fakepy::g_py.next_result = 6;
    host_tick(h, kFirstTick, true);
    TK_CHECK(log_has("automation: command=fill-rebuild seq=1 result=window-ambiguous"));
}

// The loader contract behind the defect: an exe site_verify from where a tick runs (the host's entry flag held, no loader callback
// in progress) is CIVML_ERR_PHASE whatever the window; inside a loader callback it answers.
void test_site_verify_from_a_tick_is_phase_and_inside_a_callback_it_answers() {
    Host* h = start(Case());
    CivmlModule* m = &h->modules[0];
    CivmlWindow  w = g_w[0].table;
    w.rva = kLightRva;
    CivmlSite site = {};
    site.struct_size = sizeof site;
    site.image = CIVML_IMAGE_EXE;
    site.kind = CIVML_SITE_WINDOW;
    site.window = &w;
    void* at = nullptr;
    h->entry = fake_thread();   // as host_tick holds it for the whole delivery
    h->callback_depth = 0;
    const CivmlStatus from_tick = h->api.site_verify(m, &site, &at);
    h->callback_depth = 1;      // as a phase delivery or module_init
    h->callback_thread = fake_thread();
    h->ctx = CIVML_CTX_C;
    const CivmlStatus in_callback = h->api.site_verify(m, &site, &at);
    h->callback_depth = 0;
    h->callback_thread = 0;
    h->ctx = 0;
    h->entry = 0;
    TK_CHECK_EQ(from_tick, CIVML_ERR_PHASE);
    TK_CHECK_EQ(in_callback, CIVML_OK);
}

}  // namespace

int main() {
    arena();
    TK_RUN(test_both_routines_are_located_by_scan_at_code_ready_with_every_operand_different);
    TK_RUN(test_a_command_then_only_reads_the_answer_and_its_guard_refuses_at_the_menu);
    TK_RUN(test_a_build_whose_table_holds_the_window_verifies_it_at_its_rva);
    TK_RUN(test_two_aligned_copies_are_ambiguous_and_a_changed_unmasked_byte_is_missing);
    TK_RUN(test_site_verify_from_a_tick_is_phase_and_inside_a_callback_it_answers);
    return tk_finish();
}

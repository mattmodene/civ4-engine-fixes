// tests/loader-hosted/test_reset_trace.cpp
//
// Purpose: the reset-trace test module (modules/reset-trace/) run THROUGH THE LOADER'S OWN MODULE HOST (civ4-mod-loader
//          core/modhost.cpp, the real detour planner and trampoline builder over the synthetic exe of host_fixture.h). Only the
//          signature table is replaced (the test hands the module a window computed over the synthetic exe's own bytes; the real
//          window is the game's). What is proved about the loader's side of the design, which is what lets a detour target found by a
//          RUN-TIME scan exist at all:
//          - the module declares the loader's needs bit `after-code-ready` (ABI 1.2), so the host HOLDS it while `code-ready` is not
//            delivered ("held reason=after-code-ready"): its `module_init` does not run, nothing is scanned and nothing is written;
//          - when `code-ready` is delivered (here at a later safe point, with NO mod DLL ever loaded) the host starts it, and its
//            `module_init` can use `site_verify` on the exe: the module scans the synthetic `.text` at 16-aligned offsets, finds its
//            window at exactly one, registers the detour there (`by=scan`), and the loader applies the exe plan then and there: the
//            entry jump is written at the located rva;
//          - it is no adapter: with a mod DLL loaded, a mod-DLL scan site (`site_verify`) and a mod-DLL window detour (`detour`) made
//            in its name are both CIVML_ERR_NOT_PERMITTED, and the mod DLL is not written;
//          - on a build whose table holds the window, the table rva verifies and no scan is made (`by=table`);
//          - a window that matches nowhere is one WARN line and no write, and the module is still running (never disabled): a missing
//            window turns off only this module's trace.
//          Built only by `make test-loader-hosted` (mk/loader-hosted.mk), as its own binary: module exports have one set of names per
//          binary.
// Authors: Matt Modene (@mattmodene)

#include <stdio.h>
#include <string.h>
#include <sys/mman.h>

#include "host_fixture.h"

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);

namespace {

using namespace civ4ml;
using namespace hostfx;

constexpr uint32_t kHint = 0x1F00;   // the rva a window of another build would carry: never where the routine is

WindowStore g_window;
const char* g_table_label = nullptr;   // the one build label the fake table answers for (null: every label)
bool        g_have_window = true;

// The host's code-ready probe, steered by the test: false holds code-ready back (the host retries at each safe point).
bool g_code_ready = false;
bool steered_probe(void*) {
    return g_code_ready;
}

}  // namespace

// The module's signature lookup seam (vendor/loader/lib/sigtable): the test's own table, one window over the synthetic exe.
extern "C" const CivmlWindow* civml_sig_find(const char* label, const char* name) {
    if (!g_have_window || strcmp(name, "testbuild-trace-recreate") != 0) {
        return nullptr;
    }
    if (g_table_label != nullptr && strcmp(label, g_table_label) != 0) {
        return nullptr;
    }
    return &g_window.w;
}

namespace {

struct Case {
    bool        bad_hash = false;      // the window's hash is wrong: it matches nowhere
    const char* label = "";            // the exe build label the host reports
    uint32_t    table_rva = kHint;     // the rva the table's window carries
};

// Everything up to the held module's start: the module added, host_start with code-ready held back, then code-ready delivered at the
// next safe point. No mod DLL is ever mapped or loaded.
Host* add_and_start(const Case& c, bool* held_before_ready) {
    Host* h = fresh_host(nullptr);
    reset_fakes();
    h->env.exe_build_label = c.label;
    h->env.code_ready_probe = steered_probe;
    h->env.code_ready_probe_ctx = nullptr;
    g_code_ready = false;
    g_table_label = c.label[0] != '\0' ? c.label : nullptr;
    make_window(&g_window, g_arena->exe.bytes, kDetourRva, c.bad_hash);
    g_window.w.rva = c.table_rva;
    g_have_window = true;
    HostModuleExports e = {module_describe, module_init, module_on_phase, module_shutdown};
    TK_CHECK(host_add_module(h, e, "reset-trace.dll") == CIVML_OK);
    host_start(h);
    *held_before_ready = log_has("module=reset-trace held reason=after-code-ready") && !log_has("CIV4CEF-TEST-TRACE") &&
                         h->modules[0].state == HostModState::Held && g_arena->exe.bytes[kDetourRva] == 0x55u;
    g_code_ready = true;
    host_safe_point(h);   // code-ready: the held module starts here, with no mod DLL
    TK_CHECK(engine_phase_delivered(&h->engine, CIVML_PHASE_CODE_READY));
    TK_CHECK(!h->mod_mapped);
    TK_CHECK(!h->mod.present);
    return h;
}

// A HostApi call made in the module's name as if from inside its module_init (context C, a loader callback on the holder's thread):
// what the loader answers the module itself. Restores the host's call state after.
struct AsInit {
    Host* h;
    CivmlModule* m;
    explicit AsInit(Host* host) : h(host), m(&host->modules[0]) {
        h->callback_depth = 1;
        h->callback_thread = fake_thread();
        h->entry = fake_thread();
        h->ctx = CIVML_CTX_C;
        m->in_init = true;
    }
    ~AsInit() {
        m->in_init = false;
        h->callback_depth = 0;
        h->callback_thread = 0;
        h->entry = 0;
        h->ctx = 0;
    }
};

void test_the_module_is_held_then_scans_registers_and_the_loader_applies_the_detour_at_the_located_rva() {
    bool held = false;
    Case c;
    Host* h = add_and_start(c, &held);
    TK_CHECK(held);   // held, not initialised, nothing scanned, written or logged by the module before code-ready
    TK_CHECK(log_has("CIV4CEF-TEST-TRACE reset trace on window=testbuild-trace-recreate by=scan rva=0x00001100"));
    TK_CHECK_EQ(g_arena->exe.bytes[kDetourRva], 0xE9u);   // the loader wrote the entry jump at the located rva (not at the hint)
    TK_CHECK(log_has("module=reset-trace applied plan=exe items=1"));
    TK_CHECK_EQ(host_running(h), 1u);
    TK_CHECK(!log_has("module=reset-trace disabled"));
    TK_CHECK(!log_has("mod-adapter"));
    host_exit(h);
    TK_CHECK(!log_has("not-loaded"));   // no `no-mod-dll`: nothing about the module waited for a mod DLL
}

void test_it_is_no_adapter_and_is_refused_mod_dll_writes() {
    bool held = false;
    Case c;
    Host* h = add_and_start(c, &held);
    TK_CHECK(held);
    host_mod_loaded(h, mod_span(), true, nullptr, CIVML_LOCK_HELD_BY_SELF);   // a mod DLL now exists: the refusal is the role's
    host_library_loaded(h, mod_span(), true, nullptr, 0, false);
    TK_CHECK(h->mod.present);
    TK_CHECK_EQ(host_running(h), 1u);
    static WindowStore mod_w;
    make_window(&mod_w, g_arena->mod.bytes, 0x1000);
    CivmlSite scan = {};
    scan.struct_size = sizeof scan;
    scan.image = CIVML_IMAGE_MOD_DLL;
    scan.kind = CIVML_SITE_SCAN;
    scan.window = &mod_w.w;
    CivmlSite window = scan;
    window.kind = CIVML_SITE_WINDOW;
    static void* original = nullptr;
    const uint8_t mod_before = g_arena->mod.bytes[0x1000];
    void* at = nullptr;
    CivmlStatus verify = CIVML_ERR_INTERNAL;
    CivmlStatus detour = CIVML_ERR_INTERNAL;
    {
        AsInit in(h);
        verify = h->api.site_verify(in.m, &scan, &at);
        detour = h->api.detour(in.m, &window, g_arena->wrapper, &original);
    }
    TK_CHECK_EQ(verify, CIVML_ERR_NOT_PERMITTED);   // a mod-DLL scan: adapters only
    TK_CHECK_EQ(detour, CIVML_ERR_NOT_PERMITTED);   // a mod-DLL window detour: adapters only
    TK_CHECK_EQ(g_arena->mod.bytes[0x1000], mod_before);
    TK_CHECK_EQ(host_running(h), 1u);
}

void test_a_build_whose_table_verifies_the_window_registers_it_by_table_with_no_scan() {
    bool held = false;
    Case c;
    c.label = "gog-test";
    c.table_rva = kDetourRva;
    Host* h = add_and_start(c, &held);
    TK_CHECK(held);
    TK_CHECK(log_has("reset trace on window=testbuild-trace-recreate by=table rva=0x00001100"));
    TK_CHECK_EQ(g_arena->exe.bytes[kDetourRva], 0xE9u);
    TK_CHECK_EQ(host_running(h), 1u);
}

void test_a_window_that_matches_nowhere_is_one_warn_no_write_and_the_module_keeps_running() {
    bool held = false;
    Case c;
    c.bad_hash = true;
    Host* h = add_and_start(c, &held);
    TK_CHECK(held);
    TK_CHECK_EQ(log_count("CIV4CEF-TEST-TRACE reset trace off reason=window-missing"), 1u);
    TK_CHECK(!log_has("reset trace on"));
    TK_CHECK_EQ(g_arena->exe.bytes[kDetourRva], 0x55u);   // nothing written
    TK_CHECK_EQ(host_running(h), 1u);                    // and the module was not disabled: it idles
    TK_CHECK(!log_has("module=reset-trace disabled"));
}

void test_a_table_without_the_window_is_one_warn_no_write_and_the_module_keeps_running() {
    Host* h = fresh_host(nullptr);
    reset_fakes();
    g_table_label = nullptr;
    g_have_window = false;   // the table holds no row for this module
    HostModuleExports e = {module_describe, module_init, module_on_phase, module_shutdown};
    TK_CHECK(host_add_module(h, e, "reset-trace.dll") == CIVML_OK);
    host_start(h);   // the fixture's default probe: no running module has an exe window, so code-ready comes here and it starts
    TK_CHECK_EQ(log_count("CIV4CEF-TEST-TRACE reset trace off reason=window-missing"), 1u);
    TK_CHECK_EQ(g_arena->exe.bytes[kDetourRva], 0x55u);
    TK_CHECK_EQ(host_running(h), 1u);
    g_have_window = true;
}

}  // namespace

int main() {
    TK_RUN(test_the_module_is_held_then_scans_registers_and_the_loader_applies_the_detour_at_the_located_rva);
    TK_RUN(test_it_is_no_adapter_and_is_refused_mod_dll_writes);
    TK_RUN(test_a_build_whose_table_verifies_the_window_registers_it_by_table_with_no_scan);
    TK_RUN(test_a_window_that_matches_nowhere_is_one_warn_no_write_and_the_module_keeps_running);
    TK_RUN(test_a_table_without_the_window_is_one_warn_no_write_and_the_module_keeps_running);
    return tk_finish();
}

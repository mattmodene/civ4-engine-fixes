// tests/reset-trace/test_module.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the reset-trace test module's entry points (modules/reset-trace/module.cpp)
//          against a fake loader, with the REAL compiled-in signature table (mk/reset-trace-sigtable.mk): the descriptor and its
//          inertness (describing makes no loader call); the descriptor's facts (an exe-target presentation module held as an adapter of
//          any mod DLL, no scope, no option asked for); a host that cannot say where the exe is (one WARN line, no scan, no detour, the
//          module still loads); a fake exe whose `.text` holds no match (a scan over 16-aligned offsets only, all inside `.text`, one
//          WARN line, no detour); a match at one offset (one exe window detour at that rva, one INFO line); two matches (one WARN
//          line, no detour); a detour the loader refuses at registration (one WARN line and the module still loads, so it never fails
//          the loader's init); and the replacement the detour was given: it logs the enter and exit lines around the original, passes
//          its argument through and returns its result. Synthetic exe; nothing of the game.
// Authors: Matt Modene (@mattmodene)

#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <sys/mman.h>

#include "vendor/loader/sdk/civml_sdk.h"
#include "vendor/loader/sdk/civml_thiscall.h"
#include "vendor/loader/tests/native/testkit.h"

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);

namespace {

#define TK_CHECK_STR(a, b) TK_CHECK(strcmp((a), (b)) == 0)

struct Host {
    const void* exe_base = nullptr;   // host_info's exe image (null: host_info fails)
    uint32_t    exe_size = 0;
    const char* label = "";           // host_info's exe build label
    uint32_t    match_rvas[4] = {};   // the rvas at which site_verify answers OK (0 ends the list)
    CivmlStatus detour_status = CIVML_OK;
    // what the module did
    uint32_t    total_calls = 0;
    uint32_t    site_calls = 0;
    uint32_t    site_misaligned = 0;
    uint32_t    site_min_rva = 0xFFFFFFFFu;
    uint32_t    site_max_end = 0;
    uint32_t    site_bad = 0;
    uint32_t    detours = 0;
    uint32_t    detour_image = 0;
    uint32_t    detour_kind = 0;
    uint32_t    detour_rva = 0;
    void*       detour_replacement = nullptr;
    void**      detour_original = nullptr;
    uint32_t    log_count = 0;
    char        lines[16][176] = {};
    uint32_t    levels[16] = {};
    uint32_t    option_calls = 0;
    CivmlHostApi api;

    Host() : api() {
        api.struct_size = sizeof(CivmlHostApi);
        api.abi_version = CIVML_ABI_VERSION;
        api.log = &Host::log_fn;
        api.option_get = &Host::option_fn;
        api.host_info = &Host::host_info_fn;
        api.site_verify = &Host::site_fn;
        api.detour = &Host::detour_fn;
    }
    CivmlModule* handle() { return reinterpret_cast<CivmlModule*>(this); }
    static Host* of(CivmlModule* m) { return reinterpret_cast<Host*>(m); }

    uint32_t warned() const {
        uint32_t n = 0;
        for (uint32_t i = 0; i < log_count && i < 16; ++i) {
            n += levels[i] == CIVML_LOG_WARN ? 1u : 0u;
        }
        return n;
    }
    bool logged(const char* needle) const {
        for (uint32_t i = 0; i < log_count && i < 16; ++i) {
            if (strstr(lines[i], needle) != nullptr) {
                return true;
            }
        }
        return false;
    }

    static void CIVML_CDECL log_fn(CivmlModule* self, uint32_t level, const char* text) {
        Host* h = of(self);
        ++h->total_calls;
        if (h->log_count < 16) {
            strncpy(h->lines[h->log_count], text, sizeof h->lines[0] - 1);
            h->levels[h->log_count] = level;
        }
        ++h->log_count;
    }
    static CivmlStatus CIVML_CDECL option_fn(CivmlModule* self, const char*, char*, uint32_t, uint32_t*) {
        Host* h = of(self);
        ++h->total_calls;
        ++h->option_calls;
        return CIVML_ERR_NOT_FOUND;
    }
    static CivmlStatus CIVML_CDECL host_info_fn(CivmlModule* self, CivmlHostInfo* out) {
        Host* h = of(self);
        ++h->total_calls;
        if (h->exe_base == nullptr) {
            return CIVML_ERR_UNSUPPORTED;
        }
        out->exe_base = h->exe_base;
        out->exe_image_size = h->exe_size;
        out->exe_build_label = h->label;
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL site_fn(CivmlModule* self, const CivmlSite* site, void** address) {
        Host* h = of(self);
        ++h->total_calls;
        ++h->site_calls;
        if (site == nullptr || site->image != CIVML_IMAGE_EXE || site->kind != CIVML_SITE_WINDOW || site->offset != 0 ||
            site->window == nullptr || address == nullptr) {
            ++h->site_bad;
            return CIVML_ERR_ARGUMENT;
        }
        const uint32_t rva = site->window->rva;
        h->site_misaligned += rva % 16 != 0 ? 1u : 0u;
        h->site_min_rva = rva < h->site_min_rva ? rva : h->site_min_rva;
        h->site_max_end = rva + site->window->length > h->site_max_end ? rva + site->window->length : h->site_max_end;
        for (uint32_t i = 0; i < 4 && h->match_rvas[i] != 0; ++i) {
            if (h->match_rvas[i] == rva) {
                return CIVML_OK;
            }
        }
        return CIVML_ERR_MISMATCH;
    }
    static CivmlStatus CIVML_CDECL detour_fn(CivmlModule* self, const CivmlSite* site, void* replacement, void** original) {
        Host* h = of(self);
        ++h->total_calls;
        ++h->detours;
        h->detour_image = site != nullptr ? site->image : 0;
        h->detour_kind = site != nullptr ? site->kind : 0;
        h->detour_rva = site != nullptr && site->window != nullptr ? site->window->rva : 0;
        h->detour_replacement = replacement;
        h->detour_original = original;
        return h->detour_status;
    }
};

// A fake exe image below 4 GiB: DOS and PE headers and one `.text` section at rva 0x1000, 0x400 bytes. Synthetic.
uint8_t* fake_exe() {
    static uint8_t* image = nullptr;
    if (image == nullptr) {
        void* p = mmap(nullptr, 0x2000, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_32BIT, -1, 0);
        TK_CHECK(p != MAP_FAILED);
        image = static_cast<uint8_t*>(p);
        memset(image, 0, 0x2000);
        image[0] = 'M';
        image[1] = 'Z';
        image[0x3c] = 0x80;
        memcpy(image + 0x80, "PE\0\0", 4);
        image[0x80 + 6] = 1;       // one section
        image[0x80 + 20] = 0xe0;   // the optional header's size
        uint8_t* sec = image + 0x80 + 24 + 0xe0;
        memcpy(sec, ".text\0\0\0", 8);
        sec[9] = 0x04;             // virtual size 0x400
        sec[13] = 0x10;            // rva 0x1000
    }
    return image;
}

void with_exe(Host* h) {
    h->exe_base = fake_exe();
    h->exe_size = 0x2000;
}

void test_the_descriptor_is_the_constant_the_sidecar_states() {
    Host h;
    const CivmlModuleDescriptor* d = module_describe();
    TK_CHECK(d != nullptr);
    TK_CHECK_EQ(h.total_calls, 0u);   // describing asks the loader for nothing (there is no loader to ask)
    TK_CHECK_STR(d->name, "reset-trace");
    TK_CHECK_STR(d->version, "0.1.0");
    TK_CHECK_EQ(d->abi_required, 0x00010002u);   // 1.2: the loader minor that appended after-code-ready
    TK_CHECK_EQ(d->target_kind, static_cast<uint32_t>(CIVML_TARGET_EXE));
    TK_CHECK_EQ(d->effect, static_cast<uint32_t>(CIVML_EFFECT_PRESENTATION));
    TK_CHECK_EQ(d->state, static_cast<uint32_t>(CIVML_STATE_NONE));
    TK_CHECK_EQ(d->needs, static_cast<uint32_t>(CIVML_NEEDS_AFTER_CODE_READY));   // started once code-ready is delivered; no adapter role
    TK_CHECK(d->mod_scope == nullptr);
}

void test_a_host_that_cannot_say_where_the_exe_is_gives_one_warn_and_no_scan() {
    Host h;   // host_info fails
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);   // the module still loads
    TK_CHECK_EQ(h.site_calls, 0u);
    TK_CHECK_EQ(h.detours, 0u);
    TK_CHECK_EQ(h.warned(), 1u);
    TK_CHECK(h.logged("CIV4CEF-TEST-TRACE reset trace off reason=text-unknown"));
    TK_CHECK_EQ(h.option_calls, 0u);   // it declares no option and asks for none
    module_shutdown(h.handle());
}

void test_no_match_scans_aligned_offsets_inside_text_and_registers_nothing() {
    Host h;
    with_exe(&h);   // label "": only the reference build's window, so the scan decides
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK(h.site_calls > 30u);   // 0x400 bytes of `.text`, a window of about 80: dozens of 16-aligned offsets
    TK_CHECK_EQ(h.site_misaligned, 0u);
    TK_CHECK_EQ(h.site_bad, 0u);
    TK_CHECK(h.site_min_rva >= 0x1000u);
    TK_CHECK(h.site_max_end <= 0x1400u);
    TK_CHECK_EQ(h.detours, 0u);
    TK_CHECK_EQ(h.warned(), 1u);
    TK_CHECK(h.logged("CIV4CEF-TEST-TRACE reset trace off reason=window-missing"));
    module_shutdown(h.handle());
}

void test_one_match_registers_one_exe_window_detour_at_it() {
    Host h;
    with_exe(&h);
    h.match_rvas[0] = 0x1100;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.detours, 1u);
    TK_CHECK_EQ(h.detour_image, static_cast<uint32_t>(CIVML_IMAGE_EXE));
    TK_CHECK_EQ(h.detour_kind, static_cast<uint32_t>(CIVML_SITE_WINDOW));
    TK_CHECK_EQ(h.detour_rva, 0x1100u);
    TK_CHECK(h.detour_replacement != nullptr);
    TK_CHECK(h.detour_original != nullptr);
    TK_CHECK_EQ(h.warned(), 0u);
    TK_CHECK(h.logged("reset trace on window=testbuild-trace-recreate by=scan rva=0x00001100"));
    module_shutdown(h.handle());
}

void test_two_matches_are_one_warn_and_no_detour() {
    Host h;
    with_exe(&h);
    h.match_rvas[0] = 0x1100;
    h.match_rvas[1] = 0x1200;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.detours, 0u);
    TK_CHECK_EQ(h.warned(), 1u);
    TK_CHECK(h.logged("reset trace off reason=window-ambiguous matches=2"));
    module_shutdown(h.handle());
}

void test_a_refused_detour_is_one_warn_and_the_module_still_loads() {
    Host h;
    with_exe(&h);
    h.match_rvas[0] = 0x1100;
    h.detour_status = CIVML_ERR_CONFLICT;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);   // never a failed init: the loader would disable the module whole
    TK_CHECK_EQ(h.detours, 1u);
    TK_CHECK_EQ(h.warned(), 1u);
    TK_CHECK(h.logged("reset trace off reason=detour-refused status="));
    module_shutdown(h.handle());
}

// The engine's own Recreate, as the loader's trampoline would run it: one argument (the renderer), a result in `eax`.
void*    g_seen_renderer = nullptr;
uint32_t g_original_calls = 0;
uint32_t CIVML_THISCALL fake_recreate(void* renderer) {
    g_seen_renderer = renderer;
    ++g_original_calls;
    return 1;
}

void test_the_replacement_logs_enter_and_exit_around_the_original_and_returns_its_result() {
    Host h;
    with_exe(&h);
    h.match_rvas[0] = 0x1100;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK(h.detour_original != nullptr);
    *h.detour_original = reinterpret_cast<void*>(&fake_recreate);   // what the loader writes
    uint32_t renderer_object = 0;
    auto replacement = reinterpret_cast<uint32_t(CIVML_THISCALL*)(void*)>(h.detour_replacement);
    const uint32_t before = h.log_count;
    TK_CHECK_EQ(replacement(&renderer_object), 1u);
    TK_CHECK_EQ(replacement(&renderer_object), 1u);
    TK_CHECK(g_seen_renderer == &renderer_object);
    TK_CHECK_EQ(g_original_calls, 2u);
    TK_CHECK_EQ(h.log_count - before, 4u);
    TK_CHECK_STR(h.lines[before + 0], "CIV4CEF-TEST-TRACE reset n=1 at=enter");
    TK_CHECK_STR(h.lines[before + 1], "CIV4CEF-TEST-TRACE reset n=1 at=exit");
    TK_CHECK_STR(h.lines[before + 2], "CIV4CEF-TEST-TRACE reset n=2 at=enter");
    TK_CHECK_STR(h.lines[before + 3], "CIV4CEF-TEST-TRACE reset n=2 at=exit");
    module_shutdown(h.handle());
    TK_CHECK_EQ(replacement(&renderer_object), 1u);   // after shutdown the replacement still forwards, and logs nothing
    TK_CHECK_EQ(h.log_count - before, 4u);
}

}  // namespace

int main() {
    TK_RUN(test_the_descriptor_is_the_constant_the_sidecar_states);
    TK_RUN(test_a_host_that_cannot_say_where_the_exe_is_gives_one_warn_and_no_scan);
    TK_RUN(test_no_match_scans_aligned_offsets_inside_text_and_registers_nothing);
    TK_RUN(test_one_match_registers_one_exe_window_detour_at_it);
    TK_RUN(test_two_matches_are_one_warn_and_no_detour);
    TK_RUN(test_a_refused_detour_is_one_warn_and_the_module_still_loads);
    TK_RUN(test_the_replacement_logs_enter_and_exit_around_the_original_and_returns_its_result);
    (void)module_on_phase;
    return tk_finish();
}

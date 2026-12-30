// tests/reset-trace/test_reset_trace.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the reset-trace test module's portable core
//          (modules/reset-trace/core/reset_trace.h): the exact text of the enter, exit, on and off lines, the call count, and the
//          registration: a build whose table verifies the window at its RVA registers one exe-window detour and logs one INFO line
//          (by=table); a build whose table RVA does not verify, or that has only the reference build's window, scans the `.text`
//          at 16-aligned offsets and registers on exactly one match (by=scan); no window, no match, two matches, a match outside
//          `.text` and a detour the loader refuses each give exactly one WARN line and no (further) registration. Built with
//          CIV4CEF_TEST_BUILD, as no release is. The window and the exe are synthetic.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <string.h>

#include "modules/reset-trace/core/reset_trace.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef::reset_trace;

namespace {

#define TK_CHECK_STR(a, b) TK_CHECK(strcmp((a), (b)) == 0)

uint8_t g_mask[64];

struct Fake {
    CivmlWindow        window = {g_mask, 64, 0x6000, {0}};   // the table's rva: inside kText below
    bool               has_window = true;
    bool               this_build = true;
    uint32_t           hit_rvas[4] = {};   // the rvas at which the fake exe matches (0 ends the list)
    uint32_t           hit_calls = 0;
    uint32_t           misaligned_asks = 0;
    CivmlStatus        detour_status = CIVML_OK;
    uint32_t           detours = 0;
    const CivmlWindow* detour_window = nullptr;
    uint32_t           detour_rva = 0;
    void*              detour_replacement = nullptr;
    void**             detour_original = nullptr;
    uint32_t           log_count = 0;
    uint32_t           levels[4] = {};
    char               lines[4][128] = {};

    static const CivmlWindow* window_fn(void* ctx, bool* this_build) {
        Fake* p = static_cast<Fake*>(ctx);
        *this_build = p->this_build;
        return p->has_window ? &p->window : nullptr;
    }
    static bool hit_fn(void* ctx, const CivmlWindow&, uint32_t rva) {
        Fake* p = static_cast<Fake*>(ctx);
        ++p->hit_calls;
        p->misaligned_asks += rva % 16u != 0u ? 1u : 0u;
        for (uint32_t i = 0; i < 4 && p->hit_rvas[i] != 0; ++i) {
            if (p->hit_rvas[i] == rva) {
                return true;
            }
        }
        return false;
    }
    static CivmlStatus detour_fn(void* ctx, const CivmlWindow* w, void* replacement, void** original) {
        Fake* p = static_cast<Fake*>(ctx);
        ++p->detours;
        p->detour_window = w;
        p->detour_rva = w->rva;
        p->detour_replacement = replacement;
        p->detour_original = original;
        return p->detour_status;
    }
    static void log_fn(void* ctx, uint32_t level, const char* text) {
        Fake* p = static_cast<Fake*>(ctx);
        if (p->log_count < 4) {
            strncpy(p->lines[p->log_count], text, sizeof p->lines[0] - 1);
            p->levels[p->log_count] = level;
        }
        ++p->log_count;
    }
    Port port() { return Port{this, &window_fn, &hit_fn, &detour_fn, &log_fn}; }
};

int           g_replacement_target = 0;
void*         g_original = nullptr;
CivmlWindow   g_storage = {};
// The synthetic exe: a `.text` of 0x10000 bytes at rva 0x1000.
const civml::TextRange kText = {0x1000, 0x10000};

void test_the_lines_are_exact() {
    char line[96];
    format_reset(1, true, line, sizeof line);
    TK_CHECK_STR(line, "CIV4CEF-TEST-TRACE reset n=1 at=enter");
    format_reset(12, false, line, sizeof line);
    TK_CHECK_STR(line, "CIV4CEF-TEST-TRACE reset n=12 at=exit");
    TK_CHECK(strstr(line, kResetField) != nullptr);   // the release gate's needle is in the line it rejects
    char off[128];
    format_off(Off::WindowMissing, 0, off, sizeof off);
    TK_CHECK_STR(off, "CIV4CEF-TEST-TRACE reset trace off reason=window-missing");
    format_off(Off::WindowAmbiguous, 2, off, sizeof off);
    TK_CHECK_STR(off, "CIV4CEF-TEST-TRACE reset trace off reason=window-ambiguous matches=2");
    format_off(Off::EntryOutsideText, 0, off, sizeof off);
    TK_CHECK_STR(off, "CIV4CEF-TEST-TRACE reset trace off reason=entry-outside-text");
    format_off(Off::DetourRefused, 7, off, sizeof off);
    TK_CHECK_STR(off, "CIV4CEF-TEST-TRACE reset trace off reason=detour-refused status=7");
    format_on(true, 0x5A4F90, off, sizeof off);
    TK_CHECK_STR(off, "CIV4CEF-TEST-TRACE reset trace on window=testbuild-trace-recreate by=table rva=0x005a4f90");
    format_on(false, 0x123450, off, sizeof off);
    TK_CHECK_STR(off, "CIV4CEF-TEST-TRACE reset trace on window=testbuild-trace-recreate by=scan rva=0x00123450");
    char tiny[8];
    format_reset(3, true, tiny, sizeof tiny);   // cut, terminated
    TK_CHECK_EQ(strlen(tiny), 7u);
}

void test_the_count_pairs_enters_and_exits() {
    ResetTrace t = {0, 0};
    TK_CHECK_EQ(reset_enter(&t), 1u);
    TK_CHECK_EQ(t.open, 1u);
    reset_exit(&t);
    TK_CHECK_EQ(t.open, 0u);
    TK_CHECK_EQ(reset_enter(&t), 2u);
    TK_CHECK_EQ(reset_enter(&t), 3u);   // a nested call shows as two opens
    TK_CHECK_EQ(t.open, 2u);
    reset_exit(&t);
    reset_exit(&t);
    reset_exit(&t);                     // never below zero
    TK_CHECK_EQ(t.open, 0u);
    TK_CHECK_EQ(t.n, 3u);
}

void test_a_build_with_a_verified_table_window_registers_one_detour_at_its_rva() {
    Fake p;
    p.hit_rvas[0] = 0x6000;
    TK_CHECK(register_trace(p.port(), kText, &g_storage, &g_replacement_target, &g_original));
    TK_CHECK_EQ(p.hit_calls, 1u);                  // the table rva only: no scan
    TK_CHECK_EQ(p.detours, 1u);
    TK_CHECK(p.detour_window == &g_storage);
    TK_CHECK_EQ(p.detour_rva, 0x6000u);
    TK_CHECK(p.detour_replacement == &g_replacement_target);
    TK_CHECK(p.detour_original == &g_original);
    TK_CHECK_EQ(p.log_count, 1u);
    TK_CHECK_EQ(p.levels[0], static_cast<uint32_t>(CIVML_LOG_INFO));
    TK_CHECK(strstr(p.lines[0], "reset trace on window=testbuild-trace-recreate by=table") != nullptr);
}

void test_another_build_scans_and_registers_on_exactly_one_match() {
    Fake p;
    p.this_build = false;   // only the reference build's window: the scan decides
    p.hit_rvas[0] = 0x8340;   // a 16-aligned entry inside .text (0x1000..0x11000)
    TK_CHECK(register_trace(p.port(), kText, &g_storage, &g_replacement_target, &g_original));
    TK_CHECK(p.hit_calls > 1000u);   // 0x10000 / 16 offsets (less the window's length)
    TK_CHECK_EQ(p.detours, 1u);
    TK_CHECK_EQ(p.detour_rva, 0x8340u);
    TK_CHECK_EQ(p.log_count, 1u);
    TK_CHECK(strstr(p.lines[0], "by=scan rva=0x00008340") != nullptr);
}

void test_a_table_rva_that_does_not_verify_falls_back_to_the_scan() {
    Fake p;                 // this_build is true, but the exe has the routine elsewhere
    p.hit_rvas[0] = 0x9000;
    TK_CHECK(register_trace(p.port(), kText, &g_storage, &g_replacement_target, &g_original));
    TK_CHECK_EQ(p.detour_rva, 0x9000u);
    TK_CHECK(strstr(p.lines[0], "by=scan") != nullptr);
}

void test_a_scan_asks_only_aligned_rvas() {
    Fake p;
    p.this_build = false;
    p.hit_rvas[0] = 0x2000;
    TK_CHECK(register_trace(p.port(), kText, &g_storage, &g_replacement_target, &g_original));
    TK_CHECK_EQ(p.misaligned_asks, 0u);
}

void test_no_window_is_one_warn_and_no_detour() {
    Fake p;
    p.has_window = false;
    TK_CHECK(!register_trace(p.port(), kText, &g_storage, &g_replacement_target, &g_original));
    TK_CHECK_EQ(p.detours, 0u);
    TK_CHECK_EQ(p.hit_calls, 0u);
    TK_CHECK_EQ(p.log_count, 1u);
    TK_CHECK_EQ(p.levels[0], static_cast<uint32_t>(CIVML_LOG_WARN));
    TK_CHECK_STR(p.lines[0], "CIV4CEF-TEST-TRACE reset trace off reason=window-missing");
}

void test_no_match_is_one_warn_and_no_detour() {
    Fake p;
    p.this_build = false;   // nothing in the fake exe matches
    TK_CHECK(!register_trace(p.port(), kText, &g_storage, &g_replacement_target, &g_original));
    TK_CHECK_EQ(p.detours, 0u);
    TK_CHECK_EQ(p.log_count, 1u);
    TK_CHECK_EQ(p.levels[0], static_cast<uint32_t>(CIVML_LOG_WARN));
    TK_CHECK_STR(p.lines[0], "CIV4CEF-TEST-TRACE reset trace off reason=window-missing");
}

void test_an_ambiguous_match_is_one_warn_and_no_detour() {
    Fake p;
    p.this_build = false;
    p.hit_rvas[0] = 0x2000;
    p.hit_rvas[1] = 0x4000;
    TK_CHECK(!register_trace(p.port(), kText, &g_storage, &g_replacement_target, &g_original));
    TK_CHECK_EQ(p.detours, 0u);
    TK_CHECK_EQ(p.log_count, 1u);
    TK_CHECK_EQ(p.levels[0], static_cast<uint32_t>(CIVML_LOG_WARN));
    TK_CHECK_STR(p.lines[0], "CIV4CEF-TEST-TRACE reset trace off reason=window-ambiguous matches=2");
}

void test_a_table_rva_outside_text_is_one_warn_and_no_detour() {
    Fake p;
    p.hit_rvas[0] = 0x6000;   // verifies, but the `.text` asked ends at 0x2000
    const civml::TextRange small = {0x1000, 0x1000};
    TK_CHECK(!register_trace(p.port(), small, &g_storage, &g_replacement_target, &g_original));
    TK_CHECK_EQ(p.detours, 0u);
    TK_CHECK_EQ(p.log_count, 1u);
    TK_CHECK_STR(p.lines[0], "CIV4CEF-TEST-TRACE reset trace off reason=entry-outside-text");
}

void test_a_refused_detour_is_one_warn() {
    Fake p;
    p.hit_rvas[0] = 0x6000;
    p.detour_status = CIVML_ERR_CONFLICT;
    TK_CHECK(!register_trace(p.port(), kText, &g_storage, &g_replacement_target, &g_original));
    TK_CHECK_EQ(p.detours, 1u);
    TK_CHECK_EQ(p.log_count, 1u);
    TK_CHECK_EQ(p.levels[0], static_cast<uint32_t>(CIVML_LOG_WARN));
    TK_CHECK(strstr(p.lines[0], "reset trace off reason=detour-refused status=") != nullptr);
    TK_CHECK_STR(off_word(Off::DetourRefused), "detour-refused");
}

}  // namespace

int main() {
    TK_RUN(test_the_lines_are_exact);
    TK_RUN(test_the_count_pairs_enters_and_exits);
    TK_RUN(test_a_build_with_a_verified_table_window_registers_one_detour_at_its_rva);
    TK_RUN(test_another_build_scans_and_registers_on_exactly_one_match);
    TK_RUN(test_a_table_rva_that_does_not_verify_falls_back_to_the_scan);
    TK_RUN(test_a_scan_asks_only_aligned_rvas);
    TK_RUN(test_no_window_is_one_warn_and_no_detour);
    TK_RUN(test_no_match_is_one_warn_and_no_detour);
    TK_RUN(test_an_ambiguous_match_is_one_warn_and_no_detour);
    TK_RUN(test_a_table_rva_outside_text_is_one_warn_and_no_detour);
    TK_RUN(test_a_refused_detour_is_one_warn);
    return tk_finish();
}

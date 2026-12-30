// tests/minimap/test_shell.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the lifecycle shell of the minimap module
//          (modules/minimap/core/shell.h), driven against a fake loader (tests/fixkit/fakehost.h): init and
//          the default configuration, the phases, and the all-or-nothing self-disable with one logged
//          reason (FIX-001 item 8; CML-004). Required here: the module makes no HostApi call at all in a
//          phase before code-ready; it places no hook and writes nothing; every disable is one WARN line
//          and one request, whatever the cause; and once disabled it does nothing more.
// Authors: Matt Modene (@mattmodene)

#include <stddef.h>
#include <string.h>

#include "modules/minimap/core/shell.h"
#include "tests/fixkit/fakehost.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef::minimap;

namespace {

// Two distinct windows, so a test can tell which one was verified. Their content is irrelevant: the fake
// host's site_verify never reads them.
const CivmlWindow kCreateWindow = {};
const CivmlWindow kFillWindow = {nullptr, 1u, 0u, {}};
bool              g_have_create = true;
bool              g_have_fill = true;
const char*       g_seen_label = nullptr;
char              g_seen_text[128] = {};  // the label as it read when the lookup was called

const CivmlWindow* fake_lookup(const char* label, const char* name) {
    g_seen_label = label;
    strncpy(g_seen_text, label, sizeof g_seen_text - 1);
    if (strcmp(name, kWindowCreate) == 0) {
        return g_have_create ? &kCreateWindow : nullptr;
    }
    if (strcmp(name, kWindowFill) == 0) {
        return g_have_fill ? &kFillWindow : nullptr;
    }
    return nullptr;
}

void reset_lookup() {
    g_have_create = true;
    g_have_fill = true;
    g_seen_label = nullptr;
    g_seen_text[0] = '\0';
}

CivmlPhaseInfo phase(uint32_t id, uint32_t flags = 0) {
    CivmlPhaseInfo p = {};
    p.struct_size = sizeof p;
    p.phase = id;
    p.context = CIVML_CTX_C;
    p.flags = flags;
    return p;
}

// Init a shell on a host; most tests start here.
CivmlStatus start(Shell& s, FakeHost& h) {
    reset_lookup();
    return s.init(h.handle(), &h.api, &fake_lookup);
}

}  // namespace

// ---- parse_bool

static void test_parse_bool_takes_exactly_true_and_false() {
    bool v = false;
    TK_CHECK(parse_bool("true", &v));
    TK_CHECK(v);
    TK_CHECK(parse_bool("false", &v));
    TK_CHECK(!v);
    const char* bad[] = {"", "True", "FALSE", "1", "0", "yes", "on", "true ", " true", "truee", "tru"};
    for (const char* text : bad) {
        v = true;
        TK_CHECK(!parse_bool(text, &v));
        TK_CHECK(v);  // untouched
    }
    TK_CHECK(!parse_bool(nullptr, &v));
    TK_CHECK(!parse_bool("true", nullptr));
}

// ---- init and the configuration

static void test_absent_configuration_means_the_documented_default() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    TK_CHECK(s.config.divider);  // documented default: true
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 0u);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_INFO), 1u);
    TK_CHECK(h.logged("init build=gog-4a0c27e6 divider=true"));
    TK_CHECK_EQ(h.disable_calls, 0u);
}

static void test_divider_false_is_honoured() {
    FakeHost h;
    h.divider_text = "false";
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    TK_CHECK(!s.config.divider);
    TK_CHECK(h.logged("divider=false"));
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 0u);
}

static void test_divider_true_is_honoured() {
    FakeHost h;
    h.divider_text = "true";
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    TK_CHECK(s.config.divider);
}

static void test_a_bad_option_value_keeps_the_default_and_warns_once_without_disabling() {
    const char* bad[] = {"yes", "True", "1", ""};
    for (const char* text : bad) {
        FakeHost h;
        h.divider_text = text;
        Shell s;
        TK_CHECK_EQ(start(s, h), CIVML_OK);
        TK_CHECK(s.config.divider);
        TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
        TK_CHECK(h.logged("divider is not exactly true or false"));
        TK_CHECK_EQ(h.disable_calls, 0u);
        TK_CHECK(!s.disabled);
    }
}

static void test_an_oversized_option_value_is_a_bad_value() {
    FakeHost h;
    h.divider_text = "this value is far longer than the module's buffer";
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    TK_CHECK(s.config.divider);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
}

static void test_a_failing_option_read_is_a_bad_value_not_a_disable() {
    FakeHost h;
    h.divider_text = "false";
    h.option_status = CIVML_ERR_PHASE;
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    TK_CHECK(s.config.divider);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
    TK_CHECK(h.logged("read status phase"));
}

static void test_init_reaches_the_engine_in_no_way() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    TK_CHECK_EQ(h.verify_calls, 0u);  // no site is verified before code-ready: the code is not decrypted yet
    TK_CHECK_EQ(h.hook_calls, 0u);
    TK_CHECK(g_seen_label == nullptr);  // not even the signature table is consulted
}

static void test_an_unrecognised_build_starts_and_disables_at_code_ready() {
    FakeHost h;
    h.build_label = "";
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    TK_CHECK(h.logged("init build=unknown"));
    TK_CHECK_EQ(h.disable_calls, 0u);  // the loader may still decide to deliver code-ready; the reason is logged then
}

static void test_a_failing_host_info_disables_with_one_reason() {
    FakeHost h;
    h.host_info_status = CIVML_ERR_PHASE;
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    TK_CHECK(s.disabled);
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK(strcmp(h.disable_reason, "host-info") == 0);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
}

static void test_a_table_older_than_v1_0_is_refused_and_logged() {
    FakeHost h;
    h.api.struct_size = static_cast<uint32_t>(offsetof(CivmlHostApi, request_disable));
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_ERR_UNSUPPORTED);
    TK_CHECK(!s.inited);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_ERROR), 1u);
    TK_CHECK_EQ(h.total_calls(), 1u);  // that one line and nothing else
    CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);  // a shell that never started does nothing
    TK_CHECK_EQ(h.total_calls(), 1u);
}

// A table that ends before data_write (ABI 1.6 and older), or lacks either call, is not started on.
static void test_a_table_without_the_data_calls_is_refused_and_logged() {
    for (int fault = 0; fault < 3; ++fault) {
        FakeHost h;
        if (fault == 0) {
            h.api.struct_size = offsetof(CivmlHostApi, data_claim);
        } else if (fault == 1) {
            h.api.data_claim = nullptr;
        } else {
            h.api.data_write = nullptr;
        }
        Shell s;
        TK_CHECK_EQ(start(s, h), CIVML_ERR_UNSUPPORTED);
        TK_CHECK(!s.inited);
        TK_CHECK(h.logged("no data_claim and data_write"));
        TK_CHECK_EQ(h.data_claim_calls, 0u);
    }
}

static void test_missing_arguments_are_refused() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(s.init(h.handle(), nullptr, &fake_lookup), CIVML_ERR_ARGUMENT);
    TK_CHECK_EQ(s.init(h.handle(), &h.api, nullptr), CIVML_ERR_ARGUMENT);
    TK_CHECK(!s.inited);
}

// ---- phases before code-ready: nothing at all

static void test_phases_before_code_ready_make_no_host_call() {
    const uint32_t before[] = {CIVML_PHASE_LOADED, CIVML_PHASE_GAMEDLL_MAPPED, CIVML_PHASE_GAMEDLL_READY,
                               CIVML_PHASE_PYTHON_READY, CIVML_PHASE_D3D_READY, CIVML_PHASE_SHUTDOWN};
    for (const uint32_t id : before) {
        FakeHost h;
        Shell    s;
        TK_CHECK_EQ(start(s, h), CIVML_OK);
        h.reset_record();
        const CivmlPhaseInfo p = phase(id);
        TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
        TK_CHECK_EQ(h.total_calls(), 0u);  // no log line, no read, no verification, no request, no hook
        TK_CHECK(!s.code_ready);
        TK_CHECK(!s.disabled);
    }
}

static void test_a_null_phase_is_ignored() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    h.reset_record();
    TK_CHECK_EQ(s.on_phase(nullptr), CIVML_OK);
    TK_CHECK_EQ(h.total_calls(), 0u);
}

// ---- code-ready: the pre-flight, all or nothing

static void test_code_ready_verifies_both_sites_read_only_and_logs_once() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    h.reset_record();
    const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    TK_CHECK(s.code_ready);
    TK_CHECK(!s.disabled);
    TK_CHECK_EQ(h.verify_calls, 2u);
    TK_CHECK(h.verified_sites[0].window == &kCreateWindow);
    TK_CHECK(h.verified_sites[1].window == &kFillWindow);
    for (uint32_t i = 0; i < 2; ++i) {
        const CivmlSite& site = h.verified_sites[i];
        TK_CHECK_EQ(site.struct_size, sizeof(CivmlSite));
        TK_CHECK_EQ(site.image, CIVML_IMAGE_EXE);
        TK_CHECK_EQ(site.kind, CIVML_SITE_WINDOW);
        TK_CHECK_EQ(site.offset, 0u);
        TK_CHECK(site.export_name == nullptr);
    }
    TK_CHECK(strcmp(g_seen_label, "gog-4a0c27e6") == 0);
    TK_CHECK_EQ(h.line_count, 1u);
    TK_CHECK(h.logged("code-ready build=gog-4a0c27e6 sites=2 verified"));
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.hook_calls, 0u);  // no detour, no patch, no interposition: nothing is hooked yet
}

static void test_a_late_code_ready_is_logged_as_late() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY, CIVML_PHASE_F_LATE | CIVML_PHASE_F_REPLAYED);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    TK_CHECK(h.logged("sites=2 verified late=1"));
}

static void expect_one_disable(FakeHost& h, Shell& s, const char* reason, const char* detail_part) {
    TK_CHECK(s.disabled);
    TK_CHECK(!s.code_ready);
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK(strcmp(h.disable_reason, reason) == 0);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);  // one logged reason
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_ERROR), 0u);
    TK_CHECK(h.logged(reason));
    TK_CHECK(detail_part == nullptr || h.logged(detail_part));
    TK_CHECK_EQ(h.hook_calls, 0u);
}

static void test_an_unknown_build_disables_with_one_reason_and_verifies_nothing() {
    FakeHost h;
    h.build_label = "";
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    h.reset_record();
    const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    expect_one_disable(h, s, "unknown-build", "does not recognise this exe build");
    TK_CHECK_EQ(h.verify_calls, 0u);
}

static void test_a_missing_create_window_disables_naming_it() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    g_have_create = false;
    h.reset_record();
    const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    expect_one_disable(h, s, "no-signature", "no window minimap-create for build gog-4a0c27e6");
    TK_CHECK_EQ(h.verify_calls, 0u);
}

static void test_a_missing_fill_window_disables_naming_it() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    g_have_fill = false;
    h.reset_record();
    const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    expect_one_disable(h, s, "no-signature", "no window minimap-fill for build gog-4a0c27e6");
}

static void test_a_window_that_does_not_match_is_an_offset_miss() {
    for (uint32_t which = 1; which <= 2; ++which) {
        FakeHost h;
        h.verify_fail_call = which;
        h.verify_fail_status = CIVML_ERR_MISMATCH;
        Shell s;
        TK_CHECK_EQ(start(s, h), CIVML_OK);
        h.reset_record();
        const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
        TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
        expect_one_disable(h, s, "offset-miss", which == 1 ? "window minimap-create did not verify" : "window minimap-fill did not verify");
    }
}

static void test_any_other_verification_failure_is_verify_failed() {
    FakeHost h;
    h.verify_fail_call = 2;
    h.verify_fail_status = CIVML_ERR_PHASE;
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    h.reset_record();
    const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    expect_one_disable(h, s, "verify-failed", "(phase)");
}

static void test_a_core_that_will_not_take_the_request_returns_its_status() {
    FakeHost h;
    h.disable_status = CIVML_ERR_ARGUMENT;
    h.verify_status = CIVML_ERR_MISMATCH;
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_ERR_ARGUMENT);  // a non-zero return disables the module the loader's own way
}

static void test_a_request_that_finds_the_module_already_disabled_is_not_a_failure() {
    FakeHost h;
    h.disable_status = CIVML_ERR_DISABLED;
    h.verify_status = CIVML_ERR_MISMATCH;
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
}

// ---- after a disable: nothing more, whatever arrives

static void test_after_a_disable_every_phase_is_ignored() {
    FakeHost h;
    h.verify_status = CIVML_ERR_MISMATCH;
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    TK_CHECK_EQ(h.disable_calls, 1u);
    h.reset_record();
    h.verify_status = CIVML_OK;
    const uint32_t all[] = {CIVML_PHASE_CODE_READY, CIVML_PHASE_D3D_READY, CIVML_PHASE_GAMEDLL_READY, CIVML_PHASE_SHUTDOWN};
    for (const uint32_t id : all) {
        p = phase(id);
        TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    }
    TK_CHECK_EQ(h.total_calls(), 0u);  // no second request, no second line
}

static void test_shutdown_stops_the_module() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    s.shutdown();
    h.reset_record();
    const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    TK_CHECK_EQ(h.total_calls(), 0u);
}

// ---- d3d-ready

static void test_d3d_ready_after_code_ready_is_logged_once() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    h.reset_record();
    p = phase(CIVML_PHASE_D3D_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    TK_CHECK(s.d3d_ready);
    TK_CHECK_EQ(h.line_count, 1u);
    TK_CHECK(h.logged("d3d-ready"));
    TK_CHECK_EQ(h.verify_calls + h.hook_calls + h.disable_calls, 0u);
}

static void test_d3d_ready_before_code_ready_is_remembered_not_acted_on() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    h.reset_record();
    CivmlPhaseInfo p = phase(CIVML_PHASE_D3D_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    TK_CHECK_EQ(h.total_calls(), 0u);
    TK_CHECK(s.d3d_early);
    TK_CHECK(!s.d3d_ready);
    p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    TK_CHECK(s.d3d_ready);  // acted on once the code is ready
    TK_CHECK_EQ(h.line_count, 2u);
    TK_CHECK(strstr(h.lines[0].text, "code-ready") != nullptr);
    TK_CHECK(strstr(h.lines[1].text, "d3d-ready") != nullptr);
}

static void test_d3d_ready_is_not_acted_on_when_code_ready_disabled_the_module() {
    FakeHost h;
    h.build_label = "";
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    CivmlPhaseInfo p = phase(CIVML_PHASE_D3D_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    TK_CHECK(!s.d3d_ready);
    TK_CHECK(!h.logged("d3d-ready"));
}

static unsigned lines_with(const FakeHost& h, const char* needle) {
    unsigned n = 0;
    TK_CHECK(!h.lines_overflowed());  // a count over a truncated record would be a guess
    for (uint32_t i = 0; i < h.stored_lines(); ++i) {
        n += strstr(h.lines[i].text, needle) != nullptr ? 1u : 0u;
    }
    return n;
}

static void test_a_second_code_ready_does_not_log_d3d_ready_again() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    CivmlPhaseInfo p = phase(CIVML_PHASE_D3D_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);  // early: remembered
    p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);  // acted on
    TK_CHECK(!s.d3d_early);
    TK_CHECK_EQ(lines_with(h, "d3d-ready"), 1u);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);  // a repeat, which the loader does not send
    TK_CHECK_EQ(lines_with(h, "d3d-ready"), 1u);
}

// ---- the build label is copied (review finding F4)

static void test_the_label_is_copied_not_kept() {
    FakeHost h;
    char     label[] = "gog-4a0c27e6";
    h.build_label = label;
    Shell s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    memset(label, 'X', sizeof label - 1);  // the loader's buffer is reused, as the SDK does not promise it stays
    const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
    TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    TK_CHECK(strcmp(g_seen_text, "gog-4a0c27e6") == 0);
    TK_CHECK(h.logged("code-ready build=gog-4a0c27e6"));
    TK_CHECK(g_seen_label != label);  // the lookup got the shell's own copy
}

static void test_a_label_at_the_capacity_boundary() {
    // 63 characters and the terminator fit the 64 bytes; 64 characters do not and the label is not used cut.
    char fits[kBuildLabelCapacity] = {};
    char too_long[kBuildLabelCapacity + 1] = {};
    memset(fits, 'a', kBuildLabelCapacity - 1);
    memset(too_long, 'a', kBuildLabelCapacity);
    {
        FakeHost h;
        h.build_label = fits;
        Shell s;
        TK_CHECK_EQ(start(s, h), CIVML_OK);
        const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
        TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
        TK_CHECK(strcmp(g_seen_text, fits) == 0);
        TK_CHECK(!s.disabled);
    }
    {
        FakeHost h;
        h.build_label = too_long;
        Shell s;
        TK_CHECK_EQ(start(s, h), CIVML_OK);
        TK_CHECK(h.logged("init build=unknown"));
        const CivmlPhaseInfo p = phase(CIVML_PHASE_CODE_READY);
        TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
        TK_CHECK(s.disabled);
        TK_CHECK(strcmp(h.disable_reason, "unknown-build") == 0);
        TK_CHECK(g_seen_label == nullptr);  // no lookup with a cut label
    }
}

// ---- a module that hooks nothing

static void test_a_full_session_never_calls_patch_detour_or_interpose() {
    FakeHost h;
    Shell    s;
    TK_CHECK_EQ(start(s, h), CIVML_OK);
    const uint32_t order[] = {CIVML_PHASE_LOADED, CIVML_PHASE_CODE_READY, CIVML_PHASE_GAMEDLL_MAPPED, CIVML_PHASE_GAMEDLL_READY,
                              CIVML_PHASE_PYTHON_READY, CIVML_PHASE_D3D_READY, CIVML_PHASE_SHUTDOWN};
    for (const uint32_t id : order) {
        const CivmlPhaseInfo p = phase(id);
        TK_CHECK_EQ(s.on_phase(&p), CIVML_OK);
    }
    TK_CHECK_EQ(h.hook_calls, 0u);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN) + h.lines_at(CIVML_LOG_ERROR), 0u);
}

int main() {
    TK_RUN(test_parse_bool_takes_exactly_true_and_false);
    TK_RUN(test_absent_configuration_means_the_documented_default);
    TK_RUN(test_divider_false_is_honoured);
    TK_RUN(test_divider_true_is_honoured);
    TK_RUN(test_a_bad_option_value_keeps_the_default_and_warns_once_without_disabling);
    TK_RUN(test_an_oversized_option_value_is_a_bad_value);
    TK_RUN(test_a_failing_option_read_is_a_bad_value_not_a_disable);
    TK_RUN(test_init_reaches_the_engine_in_no_way);
    TK_RUN(test_an_unrecognised_build_starts_and_disables_at_code_ready);
    TK_RUN(test_a_failing_host_info_disables_with_one_reason);
    TK_RUN(test_a_table_older_than_v1_0_is_refused_and_logged);
    TK_RUN(test_a_table_without_the_data_calls_is_refused_and_logged);
    TK_RUN(test_missing_arguments_are_refused);
    TK_RUN(test_phases_before_code_ready_make_no_host_call);
    TK_RUN(test_a_null_phase_is_ignored);
    TK_RUN(test_code_ready_verifies_both_sites_read_only_and_logs_once);
    TK_RUN(test_a_late_code_ready_is_logged_as_late);
    TK_RUN(test_an_unknown_build_disables_with_one_reason_and_verifies_nothing);
    TK_RUN(test_a_missing_create_window_disables_naming_it);
    TK_RUN(test_a_missing_fill_window_disables_naming_it);
    TK_RUN(test_a_window_that_does_not_match_is_an_offset_miss);
    TK_RUN(test_any_other_verification_failure_is_verify_failed);
    TK_RUN(test_a_core_that_will_not_take_the_request_returns_its_status);
    TK_RUN(test_a_request_that_finds_the_module_already_disabled_is_not_a_failure);
    TK_RUN(test_after_a_disable_every_phase_is_ignored);
    TK_RUN(test_shutdown_stops_the_module);
    TK_RUN(test_d3d_ready_after_code_ready_is_logged_once);
    TK_RUN(test_d3d_ready_before_code_ready_is_remembered_not_acted_on);
    TK_RUN(test_d3d_ready_is_not_acted_on_when_code_ready_disabled_the_module);
    TK_RUN(test_a_second_code_ready_does_not_log_d3d_ready_again);
    TK_RUN(test_the_label_is_copied_not_kept);
    TK_RUN(test_a_label_at_the_capacity_boundary);
    TK_RUN(test_a_full_session_never_calls_patch_detour_or_interpose);
    return tk_finish();
}

// tests/minimap/test_core_suite.cpp
//
// Purpose: the one test binary of the minimap module's portable core (target test-minimap-core, registered in
//          modules/minimap/module.mk): it joins the units' tests (the size policy, the lightmap maths, the
//          cache) and the whole-core grid tests, builds them with the core's own language flags against the
//          vendored SDK headers, and runs them under ASan and UBSan. It fails if a unit registers no test at
//          all, and prints the count of tests and checks run. The vendored files are verified before any of
//          it is built (make test depends on verify-vendor), so a changed SDK header fails the build.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "tests/minimap/suite.h"
#include "vendor/loader/sdk/civml_sdk.h"
#include "vendor/loader/tests/native/testkit.h"

namespace {

// The suite is built against the vendored SDK: the ABI version the module descriptor names, and the
// descriptor's size on a 32-bit build, are the vendored header's (a changed header changes these, and the
// vendored-file hash check refuses it earlier still).
void test_the_suite_is_built_against_the_vendored_sdk() {
    TK_CHECK_EQ(CIVML_ABI_VERSION, 0x00010007u);   // ABI 1.7: the vendored header (the loader appended `mod_folder` in 1.1, the after-code-ready needs bit in 1.2, the map watch in 1.3, the Python service bridge in 1.4, `field_offset` in 1.5 the member and data-symbol type summaries (`field_info`, `data_symbol`) in 1.6 and the claimed data write (`data_claim`, `data_write`) in 1.7); the minimap still requires 1.0
    TK_CHECK_EQ(CIVML_ABI_VERSION_MAJOR(CIVML_ABI_VERSION), 1u);
    TK_CHECK_EQ(CIVML_ABI_VERSION_MINOR(CIVML_ABI_VERSION), 7u);
    TK_CHECK(sizeof(CivmlModuleDescriptor) >= 36);
    TK_CHECK(sizeof(CivmlHostApi) >= 44);   // the table with request_disable folded in (the module needs only this part)
}

// Runs one unit and reports how many tests it ran; a unit that ran none fails the suite (unless a filter or a
// listing was asked for, which runs only some).
int g_empty_units = 0;
void unit(const char* name, void (*run)()) {
    const int before = tk_state().tests;
    run();
    const int ran = tk_state().tests - before;
    printf("unit  %s: %d test(s)\n", name, ran);
    if (ran == 0 && getenv("CIVML_TEST_FILTER") == nullptr && getenv("CIVML_TEST_LIST") == nullptr) {
        printf("FAIL  unit %s registered no test\n", name);
        ++g_empty_units;
    }
}

}  // namespace

int main() {
    TK_RUN(test_the_suite_is_built_against_the_vendored_sdk);
    unit("size-policy", &run_size_policy_tests);
    unit("lightmap", &run_lightmap_tests);
    unit("lightmap-cache", &run_lightmap_cache_tests);
    unit("core-grids", &run_core_grid_tests);
    unit("engine-inputs", &run_engine_input_tests);
    unit("build-gates", &run_build_gate_tests);
    unit("pixel-buffer", &run_pixel_buffer_tests);
    unit("takeover", &run_takeover_tests);
    unit("direct-create", &run_direct_create_tests);
    printf("minimap core suite: %d test(s), %d check(s)\n", tk_state().tests, tk_state().checks);
    const int rc = tk_finish();
    return g_empty_units != 0 ? 1 : rc;
}

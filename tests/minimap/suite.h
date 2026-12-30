// tests/minimap/suite.h
//
// Purpose: the units of the minimap core's test suite (tests/minimap/test_core_suite.cpp). Each test file of
//          the portable core registers its tests in one function, run by the suite's main, so the core's
//          tests are one binary built with the core's own flags and the vendored SDK and run under ASan and
//          UBSan (modules/minimap/module.mk, target test-minimap-core).
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_TESTS_MINIMAP_SUITE_H
#define CIV4CEF_TESTS_MINIMAP_SUITE_H

void run_size_policy_tests();      // tests/minimap/test_size_policy.cpp
void run_lightmap_tests();         // tests/minimap/test_lightmap.cpp
void run_lightmap_cache_tests();   // tests/minimap/test_lightmap_cache.cpp
void run_core_grid_tests();        // tests/minimap/test_core_grids.cpp
void run_engine_input_tests();     // tests/minimap/test_engine_inputs.cpp
void run_build_gate_tests();       // tests/minimap/test_build_gates.cpp
void run_pixel_buffer_tests();     // tests/minimap/test_pixel_buffer.cpp
void run_takeover_tests();         // tests/minimap/test_takeover.cpp
void run_direct_create_tests();    // tests/minimap/test_direct_create.cpp

#endif  // CIV4CEF_TESTS_MINIMAP_SUITE_H

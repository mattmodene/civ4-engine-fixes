# modules/minimap/module.mk
#
# Purpose: adds the minimap module (FIX-001) to the build: its DLL, and the native tests of its portable
#          core and of its exports. Included by mk/modules.mk. The DLL is build/minimap.dll; it links the
#          shared library `fixkit` (the self-disable, the log-line builder, the DLL entry point) and the
#          compile-in signature table `sigtable`, and needs a line in tools/size-budget.txt.
# Authors: Matt Modene (@mattmodene)

# The portable core. Everything the module does that is not a platform call is in modules/minimap/core: the
# lifecycle shell and the per-build gate, the size policy, the engine-input reading, the takeover (what the
# two replacement functions do) with the pixel-buffer check and the mod-export grid reader, and the lightmap
# maths with its cache. The lightmap maths and the cache are a static library of their own, `minimap-lightmap`,
# so they can be built at their own optimisation level (the vectorisable loops), and linked into the DLL by name.
MINIMAP_SIZE_POLICY := modules/minimap/core/size_policy.cpp
MINIMAP_CHECKS := modules/minimap/core/lightmap_checks.cpp
MINIMAP_LIGHTMAP := modules/minimap/core/lightmap.cpp modules/minimap/core/lightmap_cache.cpp
MINIMAP_ENGINE_INPUTS := modules/minimap/core/engine_inputs.cpp $(MINIMAP_CHECKS)
MINIMAP_TAKEOVER := modules/minimap/core/takeover.cpp modules/minimap/core/pixel_buffer.cpp \
                    modules/minimap/core/build_gates.cpp modules/minimap/core/mod_exports.cpp \
                    modules/minimap/core/direct_create.cpp
MINIMAP_CORE := modules/minimap/core/shell.cpp $(MINIMAP_ENGINE_INPUTS) $(MINIMAP_SIZE_POLICY) $(MINIMAP_TAKEOVER)

# -fno-math-errno: the lightmap takes square roots (vendor/loader/lib/fixkit/fmath.h), and with the default the compiler
# guards each with a call to the library sqrtf, which a CRT-free DLL does not have.
# -ffp-contract=off: no fused multiply-add on any host or target, so the same operations give the same bits
# (vendor/loader/lib/fixkit/fmath.h; clang's default `on` fuses wherever the target has an FMA, as on an aarch64 host or with
# -march=native). MINIMAP_FLAGS is what the native tests and the DLL share.
MINIMAP_FLAGS := -fno-math-errno -ffp-contract=off
# The target build only: SSE2 scalar arithmetic, never x87 (the pinned i686 compiler defaults to it, and a
# system mingw gcc does not). A host build must not inherit these, so the native tests do not take them.
MINIMAP_TARGET_FLAGS := $(MINIMAP_FLAGS) -msse2 -mfpmath=sse

# A test build (`make build TEST_BUILD=1`) compiles the diagnostic oracle (modules/minimap/core/oracle.h) in. A
# release build does not set the define, and `make gates` (check-no-oracle) fails any DLL that holds the oracle.
ifeq ($(TEST_BUILD),1)
MINIMAP_TARGET_FLAGS += -DCIV4CEF_TEST_BUILD=1
MINIMAP_CORE += modules/minimap/core/oracle.cpp modules/minimap/core/oracle_engine.cpp modules/minimap/core/probe.cpp \
                 modules/minimap/core/fill_trace.cpp
endif

$(eval $(call add_target_lib,minimap-lightmap,$(MINIMAP_LIGHTMAP),$(MINIMAP_TARGET_FLAGS)))

# No import library but kernel32: the module reaches the loader through the HostApi, and the system through
# the three calls of modules/minimap/engine_glue.cpp (VirtualQuery, VirtualAlloc, VirtualFree), all on the
# loader's import allow-list.
$(eval $(call add_dll,minimap,modules/minimap/module.cpp modules/minimap/engine_glue.cpp $(MINIMAP_CORE),-lkernel32,$(MINIMAP_TARGET_FLAGS),,minimap-lightmap fixkit sigtable sigtable-exe))

# Native tests (host compiler, ASan and UBSan). The shell is driven against a fake host; the exports are
# called as the loader calls them, with the signature lookup replaced by the test's own (the test file defines
# civml_sig_find, so the real table is not linked there).
$(eval $(call add_native_test,test-shell,tests/minimap/test_shell.cpp modules/minimap/core/shell.cpp modules/minimap/core/build_gates.cpp $(MINIMAP_ENGINE_INPUTS) vendor/loader/lib/fixkit/disable.cpp))
$(eval $(call add_native_test,test-module,tests/minimap/test_module.cpp tests/minimap/host_glue.cpp modules/minimap/module.cpp $(MINIMAP_CORE) $(MINIMAP_LIGHTMAP) vendor/loader/lib/fixkit/disable.cpp,,$(MINIMAP_FLAGS)))

# The core's one suite: the size policy, the lightmap maths, the cache and the whole-core grid tests in a
# single binary, compiled with the language flags of the module (the restricted C++20 subset, warnings as
# errors, and the module's own -fno-math-errno) and the vendored SDK headers, and run under ASan and UBSan
# by `make test`. It prints the count of tests and checks it ran and fails if a unit registers none.
# The suite also compiles the test-build define in (no release compile sets it) so texel_normal, the oracle's module-side
# normal, is tested here beside the code it is made of; nothing else of the core reads the define.
MINIMAP_SUITE_FLAGS := $(MINIMAP_FLAGS) -DCIV4CEF_TEST_BUILD=1
MINIMAP_SUITE_TESTS := tests/minimap/test_core_suite.cpp tests/minimap/test_size_policy.cpp \
                       tests/minimap/test_lightmap.cpp tests/minimap/test_lightmap_cache.cpp \
                       tests/minimap/test_core_grids.cpp tests/minimap/test_engine_inputs.cpp \
                       tests/minimap/test_build_gates.cpp tests/minimap/test_pixel_buffer.cpp \
                       tests/minimap/test_takeover.cpp tests/minimap/test_direct_create.cpp
# The engine-input tests run the shell against the real compiled-in signature table (the published windows).
MINIMAP_SUITE_EXTRA := modules/minimap/core/shell.cpp $(MINIMAP_ENGINE_INPUTS) $(MINIMAP_TAKEOVER) vendor/loader/lib/fixkit/disable.cpp \
                       vendor/loader/lib/sigtable/sigtable.cpp $(SIGTABLE_SRC_exe)
$(eval $(call add_native_test,test-minimap-core,$(MINIMAP_SUITE_TESTS) $(MINIMAP_SIZE_POLICY) $(MINIMAP_LIGHTMAP) $(MINIMAP_SUITE_EXTRA),,$(MINIMAP_SUITE_FLAGS)))

# The same suite at the optimisation levels the code is built at, with no sanitizer: the -O1 sanitizer build above
# never runs the vectorised loops or the code `__restrict` lets the optimiser reorder, and the DLL is built at -Os.
# A wrong aliasing claim or a vectoriser-only miscompile would show here, not under the sanitizers. Each is one
# more binary of `make test`, built with the module's language flags, warnings as errors and MINIMAP_FLAGS.
# $(eval $(call add_native_opt_test,NAME,SOURCES,OPT_FLAGS[,EXTRA_FLAGS]))
NATIVE_OPT_BASE := -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -g $(NATIVE_INC)
define add_native_opt_test
$(1)_NOBJS := $$(patsubst %.cpp,$$(NATIVE_OBJ)/$(1)/%.o,$(2))
$(call flags_stamp,$$(NATIVE_OBJ)/$(1)/.ldflags,$$(NATIVE_CXX) $(3) $$(NATIVE_OPT_BASE))
$$(NATIVE_BUILD)/$(1): $$($(1)_NOBJS) $$(NATIVE_OBJ)/$(1)/.ldflags
	@mkdir -p $$(dir $$@)
	$$(NATIVE_CXX) $(3) $$(NATIVE_OPT_BASE) -o $$@ $$($(1)_NOBJS)
$(call obj_rules,$$(NATIVE_OBJ)/$(1),$$(NATIVE_CC),$$(NATIVE_CXX),$$(NATIVE_CFLAGS),$$(NATIVE_OPT_BASE) $(3),$(4),)
-include $$($(1)_NOBJS:.o=.d)
NATIVE_TESTS += $$(NATIVE_BUILD)/$(1)
test-native: $$(NATIVE_BUILD)/$(1)
endef
MINIMAP_SUITE_SOURCES := $(MINIMAP_SUITE_TESTS) $(MINIMAP_SIZE_POLICY) $(MINIMAP_LIGHTMAP) $(MINIMAP_SUITE_EXTRA)
$(eval $(call add_native_opt_test,test-minimap-core-O2,$(MINIMAP_SUITE_SOURCES),-O2,$(MINIMAP_SUITE_FLAGS)))
$(eval $(call add_native_opt_test,test-minimap-core-Os,$(MINIMAP_SUITE_SOURCES),-Os,$(MINIMAP_SUITE_FLAGS)))

# The test-build-only oracle (modules/minimap/core/oracle.h): its own binary, compiled with the test-build define
# (which no release compile sets), so the strided walk and the difference reporting are checked with fake sources.
$(eval $(call add_native_test,test-oracle,tests/minimap/test_oracle.cpp modules/minimap/core/oracle.cpp modules/minimap/core/oracle_engine.cpp modules/minimap/core/direct_create.cpp $(MINIMAP_LIGHTMAP) $(MINIMAP_ENGINE_INPUTS),,$(MINIMAP_FLAGS) -DCIV4CEF_TEST_BUILD=1))

$(eval $(call add_native_test,test-probe,tests/minimap/test_probe.cpp modules/minimap/core/probe.cpp modules/minimap/core/direct_create.cpp $(MINIMAP_ENGINE_INPUTS),,$(MINIMAP_FLAGS) -DCIV4CEF_TEST_BUILD=1))

# The test-build-only fill and texture trace (modules/minimap/core/fill_trace.h): formatting, gating, the guarded reads.
$(eval $(call add_native_test,test-fill-trace,tests/minimap/test_fill_trace.cpp modules/minimap/core/fill_trace.cpp $(MINIMAP_ENGINE_INPUTS),,$(MINIMAP_FLAGS) -DCIV4CEF_TEST_BUILD=1))

# The gate's positive control on the REAL module: the minimap DLL built as a test build (the define set, the oracle
# compiled in and its call site in module.cpp), into build/selftest/ and never in DLLS. check-no-oracle must reject
# it (mk/oracle.mk, selftest-oracle-gate). A test build passing the gate would mean the gate cannot see the oracle in
# this DLL, which the self-test on a hand-made fixture alone would never show. It compiles the lightmap sources in directly (not
# the `minimap-lightmap` archive, which a release build makes without the define): the oracle's texel_normal is test-build code.
MINIMAP_TESTBUILD_CORE := $(filter-out modules/minimap/core/oracle.cpp modules/minimap/core/oracle_engine.cpp modules/minimap/core/probe.cpp modules/minimap/core/fill_trace.cpp,$(MINIMAP_CORE))
$(eval $(call dll_rules,minimap-testbuild,$(SELFTEST_DIR),modules/minimap/module.cpp modules/minimap/engine_glue.cpp $(MINIMAP_TESTBUILD_CORE) modules/minimap/core/oracle.cpp modules/minimap/core/oracle_engine.cpp modules/minimap/core/probe.cpp modules/minimap/core/fill_trace.cpp $(MINIMAP_LIGHTMAP),-lkernel32,$(filter-out -DCIV4CEF_TEST_BUILD=1,$(MINIMAP_TARGET_FLAGS)) -DCIV4CEF_TEST_BUILD=1,fixkit sigtable sigtable-exe))
selftest-oracle-gate: $(SELFTEST_DIR)/minimap-testbuild.dll

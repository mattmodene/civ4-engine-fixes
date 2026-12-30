# modules/reset-trace/module.mk
#
# Purpose: adds the reset-trace TEST module (FIX-001 ledger row 24) to the build: its DLL, only in a test build, and the
#          native tests of its portable core. Included by mk/modules.mk. The module is a test artefact and nothing else:
#            - `make build` (the release build, build/) never builds it: the DLL rule below exists only under TEST_BUILD=1, so
#              `DLLS`, and with it every release gate, the size budget file and `make release`, never see it;
#            - `make build TEST_BUILD=1` builds build/test/reset-trace.dll, which `make stage-test` stages in the kind=test stage
#              (tools/stage-manifest-test.txt, CEF-006 items 2 and 3), and only a `purpose=test` profile may list;
#            - its code holds the strings of tools/stagelib.py's ORACLE_NEEDLES, so `make check-no-oracle` and `make release` fail
#              any release artefact that carries it (the DLL's source is wrapped in CIV4CEF_TEST_BUILD besides).
#          It links the shared library `fixkit` (the DLL entry point) and the compile-in signature lookup `sigtable` with its own
#          one-window table (mk/reset-trace-sigtable.mk), not the minimap's exe table. Its own exe plan is the point of it: a detour
#          the loader refuses reverts this module alone, never the minimap fix.
# Authors: Matt Modene (@mattmodene)

RESET_TRACE_CORE := modules/reset-trace/core/reset_trace.cpp
RESET_TRACE_FLAGS := -DCIV4CEF_TEST_BUILD=1

ifeq ($(TEST_BUILD),1)
$(eval $(call add_target_lib,sigtable-reset-trace,$(SIGTABLE_SRC_reset_trace)))
$(eval $(call add_dll,reset-trace,modules/reset-trace/module.cpp $(RESET_TRACE_CORE),,$(RESET_TRACE_FLAGS),,fixkit sigtable sigtable-reset-trace))
endif

# Native tests (host compiler, ASan and UBSan), built with the test-build define as no release is: the core's line formats, count and
# registration (table, scan, refusals) against fakes, and the module's entry points against a fake loader.
$(eval $(call add_native_test,test-reset-trace,tests/reset-trace/test_reset_trace.cpp $(RESET_TRACE_CORE),,$(RESET_TRACE_FLAGS)))
$(eval $(call add_native_test,test-reset-trace-module,tests/reset-trace/test_module.cpp modules/reset-trace/module.cpp $(RESET_TRACE_CORE) vendor/loader/lib/sigtable/sigtable.cpp $(SIGTABLE_SRC_reset_trace),,$(RESET_TRACE_FLAGS)))

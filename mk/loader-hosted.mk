# mk/loader-hosted.mk
#
# Purpose: `make test-loader-hosted LOADER_SRC=<a civ4-mod-loader checkout>`: the off-game tests that run the
#          minimap module through the loader's own module host (tests/loader-hosted/). The host's sources
#          (core/modhost.cpp and what it needs) are NOT vendored here: they are compiled in place from the
#          checkout LOADER_SRC names, together with this repository's module sources, under the host compiler
#          with AddressSanitizer and UndefinedBehaviorSanitizer. Nothing of the checkout is copied into this
#          repository. Part of `make check`; LOADER_SRC defaults to the sibling checkout, and a missing checkout is an error,
#          never a silent skip.
# Authors: Matt Modene (@mattmodene)
#
# The checkout must be the one the vendored files were taken from: the target fails unless its SDK header is
# byte-identical to the vendored one (so the host and the module are built against one ABI).

LH_DIR := $(BUILD)/loader-hosted
LH_BIN := $(LH_DIR)/test-loader-hosted

# The loader's portable library: read from the loader's own mk/portable.mk (its PORTABLE_SOURCES list), never copied here, so a
# source the loader adds to its library (support/pdbtypes.cpp, ABI 1.5) reaches this build with no edit in this file. The .cpp entries
# are LH_LOADER_CPP and the .c entries (hook/*.c) LH_LOADER_C; all relative to LOADER_SRC. The extraction takes the
# `PORTABLE_SOURCES :=` assignment up to its first blank line, drops the continuation backslashes and the assignment head, and
# fails the build (a nonempty-list check below) if the loader's file no longer has that shape. Recursive (=) so that LOADER_SRC
# given on the command line is the one read; LOADER_SRC defaults to the sibling civ4-mod-loader checkout (a variable of the environment or the command line wins).
LOADER_SRC ?= ../civ4-mod-loader
LH_PORTABLE_LIST = $(shell sed -n '/^PORTABLE_SOURCES[[:space:]]*:=/,/^$$/p' "$(LOADER_SRC)/mk/portable.mk" | sed -e 's/^PORTABLE_SOURCES[[:space:]]*:=//' -e 's/\\$$//')
LH_LOADER_CPP := $(filter %.cpp,$(LH_PORTABLE_LIST))
LH_LOADER_C   := $(filter %.c,$(LH_PORTABLE_LIST))
# Guard: a checkout that is present must yield both lists (an absent checkout keeps its own clear message in each target).
ifneq ($(wildcard $(LOADER_SRC)/core/modhost.cpp),)
ifeq ($(strip $(LH_LOADER_CPP))$(strip $(LH_LOADER_C)),)
$(error mk/loader-hosted.mk: could not read PORTABLE_SOURCES from $(LOADER_SRC)/mk/portable.mk)
endif
endif
# The host takes 32-bit addresses (a detour's replacement must be one, as on the real target), so the test binary
# is linked at a low fixed address: no position-independent code.
LH_PIE := -fno-pie -no-pie

# This repository's module, whole (the real exports and the real compiled-in signature table data); the lookup
# seam civml_sig_find is the test's own (tests/loader-hosted/test_loader_hosted.cpp), so vendor/loader/lib/sigtable/sigtable.cpp
# is not linked.
LH_CEF_CPP := tests/loader-hosted/test_loader_hosted.cpp modules/minimap/module.cpp tests/minimap/host_glue.cpp \
              $(MINIMAP_CORE) $(MINIMAP_LIGHTMAP) vendor/loader/lib/fixkit/disable.cpp $(SIGTABLE_SRC_exe)

# The loader's support/sessionhdr.cpp (compiled in place above) includes "loader-version.h" (HOST-006 item 8), which the loader
# generates into its own build folder. That header is never read from the checkout: this repository generates its own copy into
# $(BUILD)/ with the checkout's tools/gen-loader-version.sh before every host build, and finds it through `-I"$(BUILD)"`, so no other
# folder's header, stale or absent, is picked up. The script writes the file only when its content changed. Nothing is built or run
# in the checkout.
LH_GEN_VERSION = bash "$(LOADER_SRC)/tools/gen-loader-version.sh" --out "$(BUILD)/loader-version.h"

test-loader-hosted: verify-vendor $(SIGTABLE_SRC_exe)
	@test -f "$(LOADER_SRC)/core/modhost.cpp" || { echo "test-loader-hosted: the civ4-mod-loader checkout is missing ($(LOADER_SRC)/core/modhost.cpp not found); set LOADER_SRC to it (its host sources are not vendored)" >&2; exit 2; }
	@cmp -s "$(LOADER_SRC)/sdk/civml_sdk.h" vendor/loader/sdk/civml_sdk.h || { echo "test-loader-hosted: LOADER_SRC's SDK header differs from the vendored one; refusing"; exit 2; }
	@cmp -s "$(LOADER_SRC)/tests/native/testkit.h" vendor/loader/tests/native/testkit.h || { echo "test-loader-hosted: LOADER_SRC's testkit.h differs from the vendored one; refusing"; exit 2; }
	@$(LH_GEN_VERSION)
	@mkdir -p $(LH_DIR)/obj
	@set -e; for f in $(LH_LOADER_C); do \
	  $(NATIVE_CC) -std=c11 $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) -fno-pie -I. -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/hook" -c "$(LOADER_SRC)/$$f" -o $(LH_DIR)/obj/$$(echo $$f | tr / _).o; \
	done
	$(NATIVE_CXX) -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) $(MINIMAP_FLAGS) $(LH_PIE) \
	  -I"$(BUILD)" -I. -Ivendor/loader -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/core" -I"$(LOADER_SRC)/hook" -I"$(LOADER_SRC)/tests/native" \
	  -o $(LH_BIN) $(LH_CEF_CPP) $(addprefix $(LOADER_SRC)/,$(LH_LOADER_CPP)) $(LH_DIR)/obj/*.o
	$(NATIVE_RUN_ENV) $(LH_BIN)

.PHONY: test-loader-hosted

# The C2C latitude adapter (adapters/c2c/latitude/) through the same host, with a fake mod DLL (tests/loader-hosted/
# test_c2c_latitude.cpp): its own binary, because the two modules' exports have one set of names. The adapter's builds
# table is the fixture's (tests/loader-hosted/c2c_test_builds.inc), named by -DC2C_LATITUDE_BUILDS_TABLE.
# Part of test-loader-hosted, so of `make check`.
LH_LAT_BIN := $(LH_DIR)/test-loader-hosted-latitude
LH_LAT_CPP := tests/loader-hosted/test_c2c_latitude.cpp adapters/c2c/latitude/module.cpp adapters/c2c/latitude/builds.cpp \
              lib/latitude/rows.cpp lib/latitude/core.cpp lib/latitude/host.cpp vendor/loader/lib/fixkit/disable.cpp

test-loader-hosted: test-loader-hosted-latitude

test-loader-hosted-latitude: verify-vendor
	@test -f "$(LOADER_SRC)/core/modhost.cpp" || { echo "test-loader-hosted-latitude: the civ4-mod-loader checkout is missing ($(LOADER_SRC)/core/modhost.cpp not found); set LOADER_SRC to it" >&2; exit 2; }
	@cmp -s "$(LOADER_SRC)/sdk/civml_sdk.h" vendor/loader/sdk/civml_sdk.h || { echo "test-loader-hosted-latitude: LOADER_SRC's SDK header differs from the vendored one; refusing"; exit 2; }
	@$(LH_GEN_VERSION)
	@mkdir -p $(LH_DIR)/lat-obj
	@set -e; for f in $(LH_LOADER_C); do \
	  $(NATIVE_CC) -std=c11 $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) -fno-pie -I. -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/hook" -c "$(LOADER_SRC)/$$f" -o $(LH_DIR)/lat-obj/$$(echo $$f | tr / _).o; \
	done
	$(NATIVE_CXX) -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) $(LH_PIE) \
	  -DC2C_LATITUDE_BUILDS_TABLE='"tests/loader-hosted/c2c_test_builds.inc"' \
	  -I"$(BUILD)" -I. -Ivendor/loader -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/core" -I"$(LOADER_SRC)/hook" -I"$(LOADER_SRC)/tests/native" \
	  -o $(LH_LAT_BIN) $(LH_LAT_CPP) $(addprefix $(LOADER_SRC)/,$(LH_LOADER_CPP)) $(LH_DIR)/lat-obj/*.o
	$(NATIVE_RUN_ENV) $(LH_LAT_BIN)

.PHONY: test-loader-hosted-latitude

# The stock Beyond the Sword latitude adapter (adapters/bts/latitude/), the same way (tests/loader-hosted/
# test_bts_latitude.cpp): its own binary, its real builds table (the two shipped identities), a fake game DLL carrying each
# identity in turn, and the generated signature-table data for the test that offers the real windows to the fake image (the
# lookup itself is the test's seam, so vendor/loader/lib/sigtable/sigtable.cpp is not linked). Part of test-loader-hosted.
LH_BTS_BIN := $(LH_DIR)/test-loader-hosted-bts-latitude
LH_BTS_CPP := tests/loader-hosted/test_bts_latitude.cpp adapters/bts/latitude/module.cpp adapters/bts/latitude/builds.cpp \
              lib/latitude/rows.cpp lib/latitude/core.cpp lib/latitude/host.cpp vendor/loader/lib/fixkit/disable.cpp $(SIGTABLE_SRC_bts)

test-loader-hosted: test-loader-hosted-bts-latitude

test-loader-hosted-bts-latitude: verify-vendor $(SIGTABLE_SRC_bts)
	@test -f "$(LOADER_SRC)/core/modhost.cpp" || { echo "test-loader-hosted-bts-latitude: the civ4-mod-loader checkout is missing ($(LOADER_SRC)/core/modhost.cpp not found); set LOADER_SRC to it" >&2; exit 2; }
	@cmp -s "$(LOADER_SRC)/sdk/civml_sdk.h" vendor/loader/sdk/civml_sdk.h || { echo "test-loader-hosted-bts-latitude: LOADER_SRC's SDK header differs from the vendored one; refusing"; exit 2; }
	@$(LH_GEN_VERSION)
	@mkdir -p $(LH_DIR)/bts-obj
	@set -e; for f in $(LH_LOADER_C); do \
	  $(NATIVE_CC) -std=c11 $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) -fno-pie -I. -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/hook" -c "$(LOADER_SRC)/$$f" -o $(LH_DIR)/bts-obj/$$(echo $$f | tr / _).o; \
	done
	$(NATIVE_CXX) -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) $(LH_PIE) \
	  -I"$(BUILD)" -I. -Ivendor/loader -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/core" -I"$(LOADER_SRC)/hook" -I"$(LOADER_SRC)/tests/native" \
	  -o $(LH_BTS_BIN) $(LH_BTS_CPP) $(addprefix $(LOADER_SRC)/,$(LH_LOADER_CPP)) $(LH_DIR)/bts-obj/*.o
	$(NATIVE_RUN_ENV) $(LH_BTS_BIN)

.PHONY: test-loader-hosted-bts-latitude

# `make bench-probe-scan LOADER_SRC=<checkout> TEST_BUILD=1 [PERCENT=n] [MODE=full|default]`: the Steam probe's hash scan timed natively over a
# synthetic buffer of the Steam .text's size (tests/minimap/bench_probe_scan.cpp). Not a test and not part of `make check`; the
# loader's matcher is compiled in place from the checkout (nothing copied). TEST_BUILD=1 puts the oracle's three windows in the table.
BENCH_BIN := $(LH_DIR)/bench-probe-scan
bench-probe-scan: verify-vendor $(SIGTABLE_SRC_exe)
	@test -n "$(LOADER_SRC)" || { echo "bench-probe-scan: set LOADER_SRC to a civ4-mod-loader checkout"; exit 2; }
	@test -f "$(LOADER_SRC)/core/sigmatch.cpp" || { echo "bench-probe-scan: LOADER_SRC has no core/sigmatch.cpp"; exit 2; }
	@mkdir -p $(LH_DIR)
	$(NATIVE_CXX) -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -O2 -DCIV4CEF_TEST_BUILD=1 $(MINIMAP_FLAGS) \
	  -I. -Ivendor/loader -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/core" -o $(BENCH_BIN) tests/minimap/bench_probe_scan.cpp modules/minimap/core/probe.cpp \
	  modules/minimap/core/direct_create.cpp $(MINIMAP_ENGINE_INPUTS) vendor/loader/lib/sigtable/sigtable.cpp $(SIGTABLE_SRC_exe) \
	  "$(LOADER_SRC)/core/sigmatch.cpp" "$(LOADER_SRC)/core/sha256.cpp"
	$(BENCH_BIN) $(or $(PERCENT),100) $(or $(MODE),full)

.PHONY: bench-probe-scan

# The agent-automation module (modules/automation/, CEF-005) through the same host, over the fake Python of
# tests/loader-hosted/fake_python.h (tests/loader-hosted/test_automation.cpp): the loader's real tick registration and delivery,
# session gate and `python_call` run, and only Python is faked. Its own binary, like the other modules'. The module's sources are
# compiled here for the host compiler; the DLL itself is built only by `make build-automation`. Part of test-loader-hosted.
LH_AUT_BIN := $(LH_DIR)/test-loader-hosted-automation
LH_AUT_CPP := tests/loader-hosted/test_automation.cpp modules/automation/module.cpp modules/automation/core/pump.cpp \
              modules/automation/core/iface.cpp modules/automation/core/command.cpp modules/automation/core/direct_fill.cpp modules/automation/core/map_report.cpp \
              vendor/loader/lib/fixkit/disable.cpp vendor/loader/lib/sigtable/sigtable.cpp $(SIGTABLE_SRC_automation)

test-loader-hosted: test-loader-hosted-automation

test-loader-hosted-automation: verify-vendor $(SIGTABLE_SRC_automation)
	@test -f "$(LOADER_SRC)/core/modhost.cpp" || { echo "test-loader-hosted-automation: the civ4-mod-loader checkout is missing ($(LOADER_SRC)/core/modhost.cpp not found); set LOADER_SRC to it" >&2; exit 2; }
	@cmp -s "$(LOADER_SRC)/sdk/civml_sdk.h" vendor/loader/sdk/civml_sdk.h || { echo "test-loader-hosted-automation: LOADER_SRC's SDK header differs from the vendored one; refusing"; exit 2; }
	@$(LH_GEN_VERSION)
	@mkdir -p $(LH_DIR)/aut-obj
	@set -e; for f in $(LH_LOADER_C); do \
	  $(NATIVE_CC) -std=c11 $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) -fno-pie -I. -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/hook" -c "$(LOADER_SRC)/$$f" -o $(LH_DIR)/aut-obj/$$(echo $$f | tr / _).o; \
	done
	$(NATIVE_CXX) -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) $(LH_PIE) \
	  -I"$(BUILD)" -I. -Ivendor/loader -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/core" -I"$(LOADER_SRC)/hook" -I"$(LOADER_SRC)/tests/native" -Itests/loader-hosted \
	  -o $(LH_AUT_BIN) $(LH_AUT_CPP) $(addprefix $(LOADER_SRC)/,$(LH_LOADER_CPP)) $(LH_DIR)/aut-obj/*.o
	$(NATIVE_RUN_ENV) $(LH_AUT_BIN)

.PHONY: test-loader-hosted-automation

# The automation module's direct-fill locate through the same host with windows that DO match (live-run fix, 2026-12-14;
# tests/loader-hosted/test_automation_fill.cpp): the module's real masks (the generated table's data is linked for them) and
# hashes over synthetic reference copies, planted in the synthetic exe with every wildcarded operand changed; located from the
# code-ready phase handler through the loader's real site_verify. The test supplies the lookup seam, so vendor/loader/lib/sigtable/sigtable.cpp
# is not linked. Part of test-loader-hosted.
LH_AUTF_BIN := $(LH_DIR)/test-loader-hosted-automation-fill
LH_AUTF_CPP := tests/loader-hosted/test_automation_fill.cpp modules/automation/module.cpp modules/automation/core/pump.cpp \
               modules/automation/core/iface.cpp modules/automation/core/command.cpp modules/automation/core/direct_fill.cpp modules/automation/core/map_report.cpp \
               vendor/loader/lib/fixkit/disable.cpp $(SIGTABLE_SRC_automation)

test-loader-hosted: test-loader-hosted-automation-fill

test-loader-hosted-automation-fill: verify-vendor $(SIGTABLE_SRC_automation)
	@test -f "$(LOADER_SRC)/core/modhost.cpp" || { echo "test-loader-hosted-automation-fill: the civ4-mod-loader checkout is missing ($(LOADER_SRC)/core/modhost.cpp not found); set LOADER_SRC to it" >&2; exit 2; }
	@cmp -s "$(LOADER_SRC)/sdk/civml_sdk.h" vendor/loader/sdk/civml_sdk.h || { echo "test-loader-hosted-automation-fill: LOADER_SRC's SDK header differs from the vendored one; refusing"; exit 2; }
	@$(LH_GEN_VERSION)
	@mkdir -p $(LH_DIR)/autf-obj
	@set -e; for f in $(LH_LOADER_C); do \
	  $(NATIVE_CC) -std=c11 $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) -fno-pie -I. -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/hook" -c "$(LOADER_SRC)/$$f" -o $(LH_DIR)/autf-obj/$$(echo $$f | tr / _).o; \
	done
	$(NATIVE_CXX) -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) $(LH_PIE) \
	  -I"$(BUILD)" -I. -Ivendor/loader -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/core" -I"$(LOADER_SRC)/hook" -I"$(LOADER_SRC)/tests/native" -Itests/loader-hosted \
	  -o $(LH_AUTF_BIN) $(LH_AUTF_CPP) $(addprefix $(LOADER_SRC)/,$(LH_LOADER_CPP)) $(LH_DIR)/autf-obj/*.o
	$(NATIVE_RUN_ENV) $(LH_AUTF_BIN)

.PHONY: test-loader-hosted-automation-fill

# The reset-trace test module (modules/reset-trace/) through the same host (tests/loader-hosted/test_reset_trace.cpp): held until
# code-ready by the loader's needs bit after-code-ready (ABI 1.2) and started then with no mod DLL loaded, refused mod-DLL writes (it is no
# adapter), its run-time scan of the synthetic exe's `.text`, the detour
# registered at the located rva and applied by the loader's real planner. The test supplies its own signature lookup (a window over the
# synthetic exe), so the generated table is not linked. The DLL is built only by the test build. Part of test-loader-hosted.
LH_RST_BIN := $(LH_DIR)/test-loader-hosted-reset-trace
LH_RST_CPP := tests/loader-hosted/test_reset_trace.cpp modules/reset-trace/module.cpp $(RESET_TRACE_CORE)

test-loader-hosted: test-loader-hosted-reset-trace

test-loader-hosted-reset-trace: verify-vendor
	@test -f "$(LOADER_SRC)/core/modhost.cpp" || { echo "test-loader-hosted-reset-trace: the civ4-mod-loader checkout is missing ($(LOADER_SRC)/core/modhost.cpp not found); set LOADER_SRC to it" >&2; exit 2; }
	@cmp -s "$(LOADER_SRC)/sdk/civml_sdk.h" vendor/loader/sdk/civml_sdk.h || { echo "test-loader-hosted-reset-trace: LOADER_SRC's SDK header differs from the vendored one; refusing"; exit 2; }
	@$(LH_GEN_VERSION)
	@mkdir -p $(LH_DIR)/rst-obj
	@set -e; for f in $(LH_LOADER_C); do \
	  $(NATIVE_CC) -std=c11 $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) -fno-pie -I. -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/hook" -c "$(LOADER_SRC)/$$f" -o $(LH_DIR)/rst-obj/$$(echo $$f | tr / _).o; \
	done
	$(NATIVE_CXX) -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) $(LH_PIE) $(RESET_TRACE_FLAGS) \
	  -I"$(BUILD)" -I. -Ivendor/loader -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/core" -I"$(LOADER_SRC)/hook" -I"$(LOADER_SRC)/tests/native" -Itests/loader-hosted \
	  -o $(LH_RST_BIN) $(LH_RST_CPP) $(addprefix $(LOADER_SRC)/,$(LH_LOADER_CPP)) $(LH_DIR)/rst-obj/*.o
	$(NATIVE_RUN_ENV) $(LH_RST_BIN)

.PHONY: test-loader-hosted-reset-trace

# The pak-mapping module (modules/pak-mapping/) through the same host (tests/loader-hosted/test_pak_mapping.cpp): the held start, the
# claim of the flag byte, the one patch and the writes through the loader's data_write. The test supplies the lookup seam, so
# vendor/loader/lib/sigtable/sigtable.cpp is not linked, and stands in for stub.cpp. Part of test-loader-hosted.
LH_PAK_BIN := $(LH_DIR)/test-loader-hosted-pak-mapping
LH_PAK_CPP := tests/loader-hosted/test_pak_mapping.cpp modules/pak-mapping/module.cpp $(PAK_MAPPING_CORE) vendor/loader/lib/fixkit/disable.cpp \
              $(SIGTABLE_SRC_pak_mapping)

test-loader-hosted: test-loader-hosted-pak-mapping

test-loader-hosted-pak-mapping: verify-vendor $(SIGTABLE_SRC_pak_mapping)
	@test -f "$(LOADER_SRC)/core/modhost.cpp" || { echo "test-loader-hosted-pak-mapping: the civ4-mod-loader checkout is missing ($(LOADER_SRC)/core/modhost.cpp not found); set LOADER_SRC to it" >&2; exit 2; }
	@cmp -s "$(LOADER_SRC)/sdk/civml_sdk.h" vendor/loader/sdk/civml_sdk.h || { echo "test-loader-hosted-pak-mapping: LOADER_SRC's SDK header differs from the vendored one; refusing"; exit 2; }
	@$(LH_GEN_VERSION)
	@mkdir -p $(LH_DIR)/pak-obj
	@set -e; for f in $(LH_LOADER_C); do \
	  $(NATIVE_CC) -std=c11 $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) -fno-pie -I. -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/hook" -c "$(LOADER_SRC)/$$f" -o $(LH_DIR)/pak-obj/$$(echo $$f | tr / _).o; \
	done
	$(NATIVE_CXX) -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) $(LH_PIE) \
	  -I"$(BUILD)" -I. -Ivendor/loader -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/core" -I"$(LOADER_SRC)/hook" -I"$(LOADER_SRC)/tests/native" \
	  -o $(LH_PAK_BIN) $(LH_PAK_CPP) $(addprefix $(LOADER_SRC)/,$(LH_LOADER_CPP)) $(LH_DIR)/pak-obj/*.o
	$(NATIVE_RUN_ENV) $(LH_PAK_BIN)

.PHONY: test-loader-hosted-pak-mapping

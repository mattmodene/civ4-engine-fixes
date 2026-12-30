# mk/sigtable.mk
#
# Purpose: this repository's compile-in signature tables, one per image set: the set lines of the kit's signature-table
#          fragment (vendor/loader/mk/sigtable.mk, CML-005 items 1 and 7; the generator, the lookup library and the header
#          are the kit's too). The vendored tools/gen-sigtable.py turns the committed signatures/<image>/*.sighash files of a
#          set's images into build/gen/sigtable_<set>.cpp (never committed), which is built into the target library
#          `sigtable-<set>`; the lookup is the library `sigtable`. A module DLL links them by naming `sigtable` and then its
#          set's library in the ARCHIVES argument of add_dll (the lookup first, its data after) and includes
#          vendor/loader/lib/sigtable/sigtable.h. A change to a .sighash, a new file or a removed file changes the generated
#          source of its set, so the library and every DLL that links that set and no other; a file that does not parse, or
#          breaks a window rule, fails the build with the file and line named. Nothing is read at run time.
# Authors: Matt Modene (@mattmodene)

.PHONY: selftest-sigtable

# A window file named testbuild-*.sighash is for test builds only (a test-only engine function: the oracle's sampler): it is
# compiled into a table only under TEST_BUILD=1, so a release DLL holds neither its row nor its name (tools/check-no-oracle.py
# also looks for the prefix in a built DLL). The flag is part of each set's stamp (the fragment's SIGTABLE_GEN_FLAGS), so
# toggling TEST_BUILD regenerates the tables. The generated sources are built after the vendored files verify (order-only).
SIGTABLE_ORDER_ONLY := verify-vendor
SIGTABLE_GEN_FLAGS  := $(if $(filter 1,$(TEST_BUILD)),--include-test-windows)
include vendor/loader/mk/sigtable.mk

# One table per image set, so a module links only the windows of the images it uses and no others (the size budget counts every
# byte of a DLL, and a DLL should not carry rows it never looks up):
#   exe  : exe-*       the Steam and GOG executables       modules/minimap
#   c2c  : dll-c2c-*   the Caveman2Cosmos game DLL builds  adapters/c2c/latitude
#   bts  : dll-bts-*   the stock BTS game DLL builds       adapters/bts/latitude
# A new image directory must match a set's pattern or the generator's patterns would leave it out of every DLL; a DLL for a
# new set adds one sigtable_set line here. The exe images also hold the agent-automation module's two windows (automation-*.sighash,
# the direct terrain-fill routines; CEF-005 item 10) and the reset-trace test module's one (testbuild-trace-*.sighash),
# which the minimap never looks up: they are checked with the exe image for overlap and rules, but only each module's own table
# holds them (SIGTABLE_SRC_automation and SIGTABLE_SRC_reset_trace below; the automation module is built by
# mk/automation-build.mk, the reset-trace module by the test build).
$(eval $(call sigtable_set,exe,exe-*,automation-* testbuild-trace-* pak-mapping-*))
$(eval $(call sigtable_set,c2c,dll-c2c-*))
$(eval $(call sigtable_set,bts,dll-bts-*))

# The agent-automation module's own table (the `automation-*` windows of the exe images): only its source is generated here, for the
# module's native, loader-hosted and descriptor builds; no DLL of this make links it (the module's DLL is built by
# mk/automation-build.mk, which includes the same file). The no-STL gate reads it with the other tables.
include mk/automation-sigtable.mk
# The reset-trace test module's own table (the `testbuild-trace-*` windows of the exe images, test windows included): the
# source is generated here for the module's native tests and, under TEST_BUILD=1, linked into its DLL (modules/reset-trace/module.mk).
include mk/reset-trace-sigtable.mk
# The pak-mapping module's own table (the `pak-mapping-*` windows, FIX-004): generated for its DLL and its native tests
# (modules/pak-mapping/module.mk).
include mk/pak-mapping-sigtable.mk
SIGTABLE_SRCS := $(SIGTABLE_SRC_exe) $(SIGTABLE_SRC_c2c) $(SIGTABLE_SRC_bts) $(SIGTABLE_SRC_automation) $(SIGTABLE_SRC_reset_trace) $(SIGTABLE_SRC_pak_mapping)
# mk/gates.mk is read before this file, so its `check-no-stl: ... $(SIGTABLE_SRCS)` prerequisite list expands while the
# variable is still empty (a rule's prerequisites expand when the rule is read). The default build generates the per-set
# tables before the gates run, but nothing of `make build` generates the automation table, so on a clean tree the gate would
# scan a file that does not exist. Name every table here, once the list is complete.
check-no-stl: $(SIGTABLE_SRCS)

# What the kit's own tests cannot know (CML-005 item 7: the generator, the lookup and the checks are proved in the loader): that
# each built release DLL holds the build labels of its own images and none of another module's
# (tests/tools/test_module_sigtables.py; the release DLLs are built first, then the automation module's DLL and the test build,
# whose reset-trace.dll is the other module with a hand-rolled table).
selftest-sigtable: verify-vendor build
	$(MAKE) --no-print-directory -f mk/automation-build.mk automation-dll
	$(MAKE) --no-print-directory build TEST_BUILD=1
	python3 -I -B tests/tools/test_module_sigtables.py

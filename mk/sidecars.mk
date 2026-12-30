# mk/sidecars.mk
#
# Purpose: this repository's use of the loader's module-sidecar tooling (CEF-004 part A items 3 to 5; CML-005 item 8c). The tooling is the
#          loader's build kit, vendored: vendor/loader/mk/sidecars.mk (the targets), vendor/loader/tools/check-sidecars.py (the reader and the
#          check), vendor/loader/tools/sidecar-describe.cpp (the descriptor read-back) and the kit's own tests and corpus findings list. This
#          file sets what the kit fragment expects and declares this repository's modules:
#            check-sidecars          compare every module's sidecar with the descriptor the loader's own module host reads back (the host
#                                    is compiled in place from LOADER_SRC, as `make test-loader-hosted` does) and with its sources, signature
#                                    images and default section; with TEST_BUILD=1, over tools/stage-manifest-test.txt and the test build's
#                                    sources (CEF-006 item 3). Part of `make stage-play`, `make stage-test` and `make release`.
#            selftest-sidecars       the kit's own self-test of that check, over a synthetic tree (vendor/loader/tests/tools/)
#            test-sidecar-corpus     the kit's reader over the vendored corpus and its findings list (vendor/loader/tests/tools/)
#            selftest-sidecars-repo  what only this repository can prove (tests/tools/test_repo_sidecars.py): the same check, run by the
#                                    vendored tool over copies of the real sidecars, sources and descriptors, with each fault planted
#            check-option-reads      run every module's code through the loader's own module host once per configuration case and require
#                                    the keys it asks option_get for to be exactly its declared options, each read in-range, out-of-range
#                                    and malformed (CEF-004 part A item 5, "Options against the module's reads"; the kit's
#                                    vendor/loader/tools/check-option-reads.py over the recorders vendor/loader/tools/option-reads.cpp
#                                    builds, one per `sd_module` line below). Always the for-play manifest and the for-play sources; refused
#                                    with TEST_BUILD=1 (below). Part of `make check`.
#            selftest-option-reads   the kit's own self-test of that check, over fake recorders (vendor/loader/tests/tools/)
#            selftest-option-reads-repo  what only this repository can prove (tests/tools/test_repo_option_reads.py): the check, with the real
#                                    recorders, over copies of the real sidecars with each fault planted, and the test sidecar against the
#                                    for-play run
#          The vendored files are never edited here; a fix to them is made in the loader.
# Authors: Matt Modene (@mattmodene)

# The kit fragment compiles the loader's host from LOADER_SRC (set in mk/loader-hosted.mk) and the module against the vendored headers.
LOADER_INC := -Ivendor/loader
# The manifest whose `sidecar` lines are compared: the for-play stage's, or the test stage's under TEST_BUILD=1.
SIDECAR_MANIFEST := $(if $(filter 1,$(TEST_BUILD)),tools/stage-manifest-test.txt,tools/stage-manifest.txt)
# The vendored files are verified before anything is built from them.
SIDECAR_PREP := verify-vendor
# The option-reads check runs on the for-play configuration only: the for-play manifest and the modules' release sources (the `sd_module`
# lines below compile the minimap without CIV4CEF_TEST_BUILD). The test build is excluded on purpose: it reads `probe-scan` (the Steam probe,
# compiled in only by TEST_BUILD=1), which CEF-004 item 1 leaves undeclared in the for-play sidecar, and its test sidecar declares it; checked
# against each other, the test build's read would be an undeclared read in the for-play sidecar and the test sidecar's option one no for-play
# run reads. `make check-option-reads TEST_BUILD=1` is therefore refused rather than run against the wrong pair.
OPTION_READS_MANIFEST := $(if $(filter 1,$(TEST_BUILD)),,tools/stage-manifest.txt)
# The descriptor read-back is the same for the test build: module_describe and the entry points do not depend on the test-build define, which
# only adds the oracle, the probe and the fill trace (their engine glue is not in the host glue of tests/minimap/host_glue.cpp), so the read-back
# compiles without it and the test sidecar is compared with the same descriptor.

include vendor/loader/mk/sidecars.mk

# One command per module: its own sources (the same sets the loader-hosted tests link). $(1) the stem, $(2) the module's sources, $(3) extra
# compile flags (see the kit fragment). The file label handed to the host is `<stem>.dll`.
$(eval $(call sd_module,minimap,modules/minimap/module.cpp tests/minimap/host_glue.cpp $(MINIMAP_CORE) $(MINIMAP_LIGHTMAP) vendor/loader/lib/fixkit/disable.cpp,$(MINIMAP_FLAGS)))
# The reset-trace module exists only as a test module (CEF-006 item 3: the test stage alone, tools/stage-manifest-test.txt), so its sidecar is
# checked with the test manifest only. Its line also declares a recorder rule (the kit's `sd_module` makes both commands), which nothing
# builds: the option-reads check is refused with TEST_BUILD=1, the only configuration in which the module is declared, and the module is out of
# its scope on purpose (its test sidecar declares no option and its sources ask option_get for none; the `enabled` key is the loader's).
ifeq ($(TEST_BUILD),1)
$(eval $(call sd_module,reset-trace,modules/reset-trace/module.cpp $(RESET_TRACE_CORE),$(RESET_TRACE_FLAGS)))
endif
ifneq ($(TEST_BUILD),1)   # only the minimap has a test build (CEF-006)
# stub.cpp is inert in this host build.
$(eval $(call sd_module,pak-mapping,modules/pak-mapping/module.cpp modules/pak-mapping/stub.cpp $(PAK_MAPPING_CORE) vendor/loader/lib/fixkit/disable.cpp,))
$(eval $(call sd_module,c2c-latitude,adapters/c2c/latitude/module.cpp adapters/c2c/latitude/builds.cpp lib/latitude/rows.cpp lib/latitude/core.cpp lib/latitude/host.cpp vendor/loader/lib/fixkit/disable.cpp,))
$(eval $(call sd_module,bts-latitude,adapters/bts/latitude/module.cpp adapters/bts/latitude/builds.cpp lib/latitude/rows.cpp lib/latitude/core.cpp lib/latitude/host.cpp vendor/loader/lib/fixkit/disable.cpp,))
endif

# The PDB request lists (the names a module looks up in the user's PDB map, HOOK-004): each passes the kit's lint. That a module whose
# sidecar needs `pdb-map` has its list, and the reverse, is held by tools/stage.sh when it stages the list.
PDB_REQUEST_LISTS := $(wildcard modules/*/*.pdb-requests.txt adapters/*/*/*.pdb-requests.txt)

.PHONY: check-pdb-requests
check-pdb-requests: verify-vendor
	@test -n '$(strip $(PDB_REQUEST_LISTS))' || { echo "check-pdb-requests: no request list found" >&2; exit 1; }
	@for list in $(PDB_REQUEST_LISTS); do python3 -I -B vendor/loader/tools/check-pdb-requests.py "$$list" || exit 1; done

# The kit's own targets run from the vendored files alone; the test of the real sidecars needs the real descriptors.
test-sidecar-corpus: verify-vendor
selftest-sidecars: verify-vendor

.PHONY: selftest-sidecars-repo
selftest-sidecars-repo: $(SD_DESCRIBES)
	python3 -I -B tests/tools/test_repo_sidecars.py $(BUILD)/sidecars/selftest.$(SELFTEST_RUN) $(SD_DIR)
	@rm -rf $(BUILD)/sidecars/selftest.$(SELFTEST_RUN)

selftest-option-reads: verify-vendor
.PHONY: selftest-option-reads-repo
ifeq ($(TEST_BUILD),1)
check-option-reads selftest-option-reads-repo:
	@echo "$@: TEST_BUILD=1 is refused: the option-reads check runs on the for-play configuration only (mk/sidecars.mk; CEF-004 item 5)" >&2; exit 2
else
selftest-option-reads-repo: $(SD_OPTION_READS)
	env $(NATIVE_RUN_ENV) python3 -I -B tests/tools/test_repo_option_reads.py $(BUILD)/sidecars/option-reads-selftest.$(SELFTEST_RUN) $(SD_DIR)
	@rm -rf $(BUILD)/sidecars/option-reads-selftest.$(SELFTEST_RUN)
endif

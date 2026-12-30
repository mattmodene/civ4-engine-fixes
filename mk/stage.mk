# mk/stage.mk
#
# Purpose: `make stage-play` (the for-play stage) and `make stage-test` (the test stage, CEF-006), both written by tools/stage.sh, their
#          negative controls (`make selftest-stage`, `make selftest-stage-play`, `make selftest-stage-test`) and `make check-test-stage`.
#          Each refreshes its canonical path in place (HOST-007 item 4). Staging installs nothing: no target of this repository
#          writes into a game folder (AGENTS.md, hard constraints).
# Authors: Matt Modene (@mattmodene)

.PHONY: selftest-stage stage-play selftest-stage-play stage-test check-test-stage selftest-stage-test fresh-dll selftest-fresh-build

# The DLLs against a second build from nothing (tools/fresh-build.sh), part of every stage goal: make's file times and the variables it
# was given are not taken on trust. The automation module's own goal is fresh-automation-dll (mk/automation-package.mk).
fresh-dll: build
	bash tools/fresh-build.sh $(BUILD) $(if $(TEST_BUILD),test,release) "$(LOADER_SRC)" $(DLLS)

# The positive control: real stage goals over a source that changed with an old file time (tests/tools/test_fresh_build.py).
selftest-fresh-build: $(TC_STAMP)
	python3 -I -B tests/tools/test_fresh_build.py $(BUILD) "$(LOADER_SRC)"

# The merged civ4ml.ini is checked by the loader's own HOST-004 parser (support/ini.cpp), not a second one: tools/ini-check.cpp
# is compiled in place from the civ4-mod-loader checkout LOADER_SRC (default: the sibling checkout; nothing is copied here)
# with the host compiler. A missing checkout is an error, never a skip.
LOADER_SRC ?= ../civ4-mod-loader
INI_CHECK := $(BUILD)/tools/ini-check

# The command depends on every source it compiles, so a changed parser (or header) in the checkout rebuilds it. A missing
# parser source runs the rule below, which says so and fails, instead of make's bare "no rule" message.
INI_CHECK_DEPS := $(LOADER_SRC)/support/ini.cpp $(wildcard $(LOADER_SRC)/support/*.h)

$(LOADER_SRC)/support/ini.cpp:
	@echo "ini-check: the civ4-mod-loader checkout is missing ($(LOADER_SRC)/support/ini.cpp not found); set LOADER_SRC to it (its parser is not vendored)" >&2; exit 2

$(INI_CHECK): tools/ini-check.cpp $(INI_CHECK_DEPS)
	@mkdir -p $(BUILD)/tools
	$(NATIVE_CXX) -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -O1 -I"$(LOADER_SRC)" -I. -o $@ tools/ini-check.cpp "$(LOADER_SRC)/support/ini.cpp"

# The loader's shared stage checker (HOST-007 item 6, support/stagecheck: the path, link and manifest rules, the stage.ini marker and
# the layout) as a command, compiled in place from the same checkout and never copied or vendored (CEF-004 part A item 4). `build/tools/stage-check`
# is the loader's own command (tools/civml-stage-check.cpp, the directory walk and the SHA-256 reads included), built from the sources and
# headers the loader publishes in mk/stagecheck-sources.mk (STAGE_CHECK_SOURCES, STAGE_CHECK_HEADERS; CML-005 item 1),
# as civ4-great-projects does. `make stage-play` runs it over the finished stage. `-include` so that a missing checkout reaches the
# recipe's own message instead of a make parse error.
STAGE_CHECK := $(BUILD)/tools/stage-check
-include $(LOADER_SRC)/mk/stagecheck-sources.mk

$(STAGE_CHECK): $(addprefix $(LOADER_SRC)/,$(STAGE_CHECK_SOURCES)) $(wildcard $(addprefix $(LOADER_SRC)/,$(STAGE_CHECK_HEADERS)))
	@test -f '$(LOADER_SRC)/tools/civml-stage-check.cpp' && test -f '$(LOADER_SRC)/mk/stagecheck-sources.mk' || { echo "stage-check: the civ4-mod-loader checkout is missing (or lacks tools/civml-stage-check.cpp and mk/stagecheck-sources.mk) at $(LOADER_SRC); set LOADER_SRC to it (its stage checker is not vendored)" >&2; exit 2; }
	@mkdir -p $(BUILD)/tools
	$(NATIVE_CXX) -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -O1 -I"$(LOADER_SRC)" -o $@ $(addprefix "$(LOADER_SRC)/,$(addsuffix ",$(STAGE_CHECK_SOURCES)))

# `make stage-play [OUT=dir] [ALLOW_OUTSIDE=1]` (CEF-004 part A item 3, HOST-007 item 4): the for-play stage, a modules-only stage that follows
# HOST-007: civ4ml/modules/<name>.dll and <name>.module.ini for each fix and adapter, the merged default configuration at civ4ml/civ4ml.ini
# (input only, never installed), the marker stage.ini and MANIFEST.sha256, in stage/play by default (git-ignored). The target is new, empty or
# a for-play stage of this producer, which is replaced atomically; any other occupant is refused. It runs check-sidecars first (every
# sidecar against the descriptor the loader's module host reads back), the oracle and automation scans, and checks the finished stage with the
# loader's stage checker before it takes its place. Installs nothing, never stages the agent-automation module (a separate developer stage,
# `make stage-automation`) and is refused for a test build (`TEST_BUILD=1`): a test build is only ever a kind=test stage (CEF-006 item 5).
stage-play: refuse-build-override refuse-test-build fresh-dll check-no-oracle check-no-automation check-sidecars $(INI_CHECK) $(STAGE_CHECK)
	bash tools/stage.sh --for-play --ini-check $(INI_CHECK) --stage-check $(STAGE_CHECK) --describe-dir $(SD_DIR) --out "$(or $(OUT),stage/play)" $(if $(ALLOW_OUTSIDE),--allow-outside)

# tools/stage.sh and tools/stage-automation.sh take their DLLs from build/ (build/test/) by name. Under a BUILD= override a stage goal
# would build and compare one directory and stage another, so it is refused (BUILD_GIVEN, set in the Makefile).
.PHONY: refuse-build-override
refuse-build-override:
ifneq ($(BUILD_GIVEN),)
	@echo "refused: BUILD=$(BUILD_GIVEN): the stage goals and release stage the DLLs of build/, not of another build directory; run them without BUILD=" >&2; exit 1
endif

# The test build is never an input of a release artefact (CEF-006 item 5, first layer): stage-play, stage-automation and release list this first.
# `make stage-play TEST_BUILD=1` is therefore refused before anything is built (the build it would stage is build/test/, the test build).
.PHONY: refuse-test-build
refuse-test-build:
	@if [ "$(TEST_BUILD)" = 1 ]; then echo "refused: TEST_BUILD=1 builds the test build into build/test/, which is only ever staged by make stage-test as a kind=test stage (CEF-006 item 5); stage-play, stage-automation and release take no test build" >&2; exit 1; fi

# `make stage-test [OUT=dir] [ALLOW_OUTSIDE=1]` (CEF-006 item 3): the test stage. It builds the test build into build/test/ itself (a make of its
# own with TEST_BUILD=1, so the release build in build/ is untouched), stages it as a kind=test stage in stage/test by default (refreshed in
# place), with the module's test sidecar (modules/<id>/test/), and runs check-test-stage over the result. Installs nothing.
ifeq ($(TEST_BUILD),1)
stage-test: refuse-build-override fresh-dll check-no-automation check-sidecars $(INI_CHECK) $(STAGE_CHECK)
	bash tools/stage.sh --test --ini-check $(INI_CHECK) --stage-check $(STAGE_CHECK) --describe-dir $(SD_DIR) --out "$(or $(OUT),stage/test)" $(if $(ALLOW_OUTSIDE),--allow-outside)
	$(MAKE) --no-print-directory check-test-stage STAGE="$(or $(OUT),stage/test)"
else
stage-test:
	$(MAKE) --no-print-directory stage-test TEST_BUILD=1
endif

# check-test-stage [STAGE=dir] (default stage/test): the stage is a kind=test stage from this producer at the version source, holds exactly each
# module's test DLL with its sidecar, the default configuration and the two never-installed files, every DLL holds the oracle marker
# (tools/check-no-oracle.py --require) and none the automation marker, the sidecars agree with their descriptors, and the loader's stage
# checker accepts it under the test mask and refuses it under the for-play and developer masks (tools/check-test-stage.py).
# The directory STAGE names only when the command line gave it (mk/automation-package.mk keeps its own default, stage/automation, in STAGE).
TEST_STAGE_DIR = $(if $(filter command line,$(origin STAGE)),$(STAGE),stage/test)
ifeq ($(TEST_BUILD),1)
check-test-stage: verify-vendor check-sidecars $(STAGE_CHECK)
	python3 -I -B tools/check-test-stage.py "$(TEST_STAGE_DIR)" --stage-check $(STAGE_CHECK) --describe-dir $(SD_DIR) --manifest tools/stage-manifest-test.txt
else
check-test-stage:
	$(MAKE) --no-print-directory check-test-stage TEST_BUILD=1 $(if $(filter command line,$(origin STAGE)),STAGE="$(STAGE)")
endif

# The negative controls of the test stage (tools/selftest-stage-test.sh): a real stage-test over the real test build, then each fault. The
# release build is a prerequisite as well: a release DLL planted in a test stage is one of the faults.
ifeq ($(TEST_BUILD),1)
selftest-stage-test: verify-vendor $(DLLS) $(INI_CHECK) $(STAGE_CHECK) $(SD_DESCRIBES)
	INI_CHECK=$(INI_CHECK) STAGE_CHECK=$(STAGE_CHECK) DESCRIBE_DIR=$(SD_DIR) bash tools/selftest-stage-test.sh $(DLLS)
else
selftest-stage-test: build
	@for goal in stage-play stage-automation release; do \
	    if $(MAKE) --no-print-directory $$goal TEST_BUILD=1 > /dev/null 2>&1; then \
	        echo "selftest-stage-test: FAILED: make $$goal TEST_BUILD=1 was accepted (a test build is never staged by it or released)"; exit 1; fi; \
	done; echo "selftest-stage-test: make stage-play, stage-automation and release are each refused with TEST_BUILD=1"
	$(MAKE) --no-print-directory selftest-stage-test TEST_BUILD=1
endif

# The negative controls of the for-play stage (tools/selftest-stage-play.sh): a real stage-play over the real build, then each fault.
selftest-stage-play: verify-vendor $(DLLS) $(INI_CHECK) $(STAGE_CHECK) $(SD_DESCRIBES)
	INI_CHECK=$(INI_CHECK) STAGE_CHECK=$(STAGE_CHECK) DESCRIBE_DIR=$(SD_DIR) bash tools/selftest-stage-play.sh $(DLLS)

# The built module DLLs are named so the self-test can require a manifest line for each one and no line for a
# DLL the build no longer makes. INI_CHECK is the loader's parser as a command, for the merged-configuration cases.
selftest-stage: verify-vendor $(DLLS) $(INI_CHECK) $(STAGE_CHECK) $(SD_DESCRIBES)
	INI_CHECK=$(INI_CHECK) STAGE_CHECK=$(STAGE_CHECK) DESCRIBE_DIR=$(SD_DIR) bash tools/selftest-stage.sh $(DLLS)
	INI_CHECK=$(INI_CHECK) STAGE_CHECK=$(STAGE_CHECK) DESCRIBE_DIR=$(SD_DIR) python3 -I -B tests/tools/test_selftest_stage_concurrent.py $(INI_CHECK) $(DLLS)

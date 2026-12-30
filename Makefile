# Makefile
#
# Purpose: the repository's single command surface. It builds one DLL per fix or adapter
#          against the vendored loader SDK with the loader's pinned toolchain and build macros
#          (CEF-001 items 1, 3 and 6), gates them, and runs the no-bytes gate over the committed
#          files. Run `make help`. Reusable pieces: vendor/loader/ (the loader's files, hash-pinned,
#          never edited here), mk/ and tools/ (this repository's own).
# Authors: Matt Modene (@mattmodene)
#
# Run from the repository root. Needs: GNU make, bash, curl, tar, xz, sha256sum, git, python3.
# The compiler is the llvm-mingw release pinned in vendor/loader/toolchain.lock, fetched and
# sha256-verified on demand into .toolchain/ (git-ignored), never taken from the system.

.DEFAULT_GOAL := help

# Python is run as `python3 -I -B`: a vendored tool that imports a sibling (check-imports.py imports
# pereader.py) would otherwise write a __pycache__ into vendor/loader/, which the vendored-file check
# rightly reports as an unrecorded file (-I ignores PYTHONDONTWRITEBYTECODE, so the flag is -B).

# The vendored build macros (BUILD, flags, add_dll, dll_rules, add_target_lib) are relocatable: they find
# the loader's script, lock and runtime source under LOADER_PREFIX, and pass TOOLCHAIN_ARGS to the script
# (the lock to honour and where to fetch to). Absolute paths keep TC_BIN absolute, as it is in the loader.
# TOOLCHAIN_ARGS is shell text, so each path is single-quoted (a checkout path with a space reaches the
# script as one argument; a quote inside a path is escaped). These are set here, so an environment variable
# of the same name never wins (the vendored mk/common.mk ignores one besides).
shq = '$(subst ','\'',$(1))'
LOADER_PREFIX  := vendor/loader/
TOOLCHAIN_ARGS := --lock $(call shq,$(CURDIR)/vendor/loader/toolchain.lock) --dir $(call shq,$(CURDIR)/.toolchain)

# A test build (`make build TEST_BUILD=1`, CEF-006 item 2) writes build/test/ (test/ under a BUILD= given on the command line), so it and the release build in build/ coexist and are
# both current at once: BUILD is overridden before the vendored macros are included (an `override` is not reassigned by their plain
# `BUILD := build`), and everything they derive (objects, libraries, DLLS, the selftest directory) follows it. `make stage-test` runs the
# test build itself. The variable is read from the command line, never from the environment.
ifeq ($(origin TEST_BUILD),environment)
$(error TEST_BUILD is a make command-line variable (make build TEST_BUILD=1), not an environment variable)
endif
# A BUILD= given on the command line, other than build: the stage goals and release refuse it (refuse-build-override, mk/stage.mk), because
# the staging scripts take their DLLs from build/ by name. Read here, before the test build's own override below.
BUILD_GIVEN := $(if $(filter command line,$(origin BUILD)),$(filter-out build,$(BUILD)))
ifeq ($(TEST_BUILD),1)
override BUILD := $(if $(filter command line,$(origin BUILD)),$(BUILD),build)/test
endif
include vendor/loader/mk/common.mk

# A BUILD= override (a second build directory, as parallel agents use to build, gate and test; no stage goal and no release takes one) must sit
# under build/ (`BUILD=build/mine`) or
# outside the repository (an absolute path). The no-bytes gate scans every untracked file that .gitignore does not
# ignore, and .gitignore ignores build/ only, so `BUILD=build-x` fails `make check` at check-nobytes after the whole
# build. The gate is deliberately not told to skip a directory: it must keep scanning every real source path.
ifneq ($(filter-out build build/%,$(filter-out /%,$(BUILD))),)
$(error BUILD=$(BUILD) is a relative directory outside build/, which the no-bytes gate would scan as untracked files; use BUILD=build/NAME or an absolute path outside the repository)
endif
include mk/vendor.mk
include mk/gates.mk
include mk/oracle.mk
include mk/automation.mk
include mk/signatures.mk
include mk/sigtable.mk
include mk/nobytes.mk
# The kit's native tests take the vendor directory as an include root too (the kit's own includes are loader-relative).
NATIVE_INC := -I. -Ivendor/loader
include vendor/loader/mk/native-test-core.mk
# Every native test binary (and the loader-hosted one) runs under `timeout`, so a hung test fails (exit 124) instead of spinning
# for hours. The vendored runner prefixes each binary with `env $(NATIVE_RUN_ENV)`, which here ends in the timeout command.
NATIVE_TEST_TIMEOUT ?= 300
NATIVE_RUN_ENV += timeout -k 10 $(NATIVE_TEST_TIMEOUT)
# The native tests compile with the vendored test runner (tests/native/testkit.h): the files verify first. This
# line stays before the includes that add the test binaries, so the check is the first prerequisite.
test-native: verify-vendor
include mk/overlay-test.mk
include mk/harness.mk
include vendor/loader/mk/fixkit.mk
include mk/latitude.mk
include mk/identity.mk
include mk/modules.mk
include mk/loader-hosted.mk
include mk/py24.mk
include mk/sidecars.mk
include mk/memory.mk
include mk/stage.mk
include mk/automation-package.mk
include mk/release.mk

# A recipe that fails leaves no half-written target: a failed link deletes the DLL it was writing.
.DELETE_ON_ERROR:

.PHONY: help toolchain toolchain-verify build gates check clean

# `check` lists its prerequisites in the order they must run (vendor verification before anything is
# built from the vendored files, build before gates); a parallel make could reorder them.
.NOTPARALLEL:

help:
	@echo "make toolchain          fetch the pinned toolchain (vendor/loader/toolchain.lock) and verify its sha256"
	@echo "make toolchain-verify   re-hash the cached archive against the lock (no network)"
	@echo "make verify-vendor      recompute the SHA-256 of every file vendored from the loader against vendor/loader/pins.txt"
	@echo "make selftest-vendor    prove verify-vendor fails on a planted change, a missing file and a stray file"
	@echo "make build              build every module DLL (build/*.dll) with the pinned compiler; verifies the vendored files first"
	@echo "make build TEST_BUILD=1 build the test build (the oracle and the Steam probe compiled in) into build/test/, beside the release build; never staged by stage-play, stage-automation or release"
	@echo "make check-imports      fail on any import of a built DLL outside the loader's vendored import allow-list"
	@echo "make check-size         fail on a built DLL over its budget in tools/size-budget.txt, or with none"
	@echo "make check-exports      fail on a built module DLL whose export table is not exactly the loader's four entry points"
	@echo "make check-no-ctors     fail on any object or archive linked into a module DLL with a start-up or shutdown table section or a __builtin_cpu_* reference (the loader's vendored gate; coding standard rules 14 and 19)"
	@echo "make check-no-stl       fail on any include of a standard header outside the loader's allow-list, or a std:: name beyond span, array, optional, over the sources linked into the module DLLs (rules 5 and 6)"
	@echo "make gates              check-imports, check-size, check-exports, check-no-ctors and check-no-stl"
	@echo "make test               build and run the native tests of the portable code (host compiler, ASan and UBSan)"
	@echo "make test-overlay        the offline tests of the overlay-alignment analysis tool over synthetic pictures (part of make test)"
	@echo "make fresh-dll           the built DLLs against a second build from nothing (part of every stage goal); selftest-fresh-build proves it"
	@echo "make selftest-stage     prove the staging script stages only built files, fails on a missing one, refuses a game, Steam, Proton or Wine location, refreshes a stage of the same producer and kind in place and refuses any other occupant"
	@echo "make stage-play [OUT=dir]  stage the for-play stage (HOST-007): each module's DLL and sidecar, the merged default civ4ml.ini, the stage.ini marker and MANIFEST.sha256, into stage/play (refreshed in place); built fail-clean and checked by the loader's stage checker and check-sidecars; installs nothing"
	@echo "make stage-test [OUT=dir]  build the test build (build/test/) and stage it as a kind=test stage (CEF-006): the oracle-bearing minimap DLL, the test sidecar, the default configuration, stage.ini and MANIFEST.sha256, into stage/test (refreshed in place); checked by check-test-stage; installs nothing"
	@echo "make check-test-stage [STAGE=dir]  check a test stage (default stage/test): the loader's stage checker accepts it under the test mask and refuses it under the for-play and developer masks, kind=test from civ4-engine-fixes at the version source, the DLL holds the oracle marker, the sidecar passes check-sidecars"
	@echo "make selftest-stage-test  a real test stage, then each fault planted (a release DLL, a wrong kind, a tampered stage, an occupied target)"
	@echo "make check-pdb-requests  lint each module's PDB request list (*.pdb-requests.txt) with the kit's check-pdb-requests.py"
	@echo "make check-sidecars     compare every module's sidecar with the descriptor the loader's own module host reads back, the signature-image sets and the default section"
	@echo "make selftest-sidecars  plant each fault the sidecar check must reject (both directions) and require the clean copy to pass"
	@echo "make test-sidecar-corpus  run the kit's read_sidecar over every case of the loader's vendored sidecar corpus and compare with each .expect; fails on a disagreement not listed in vendor/loader/tests/tools/sidecar-corpus-findings.txt"
	@echo "make selftest-stage-play  make a real for-play stage and plant each fault: a manifest fault, a late failure that must leave nothing, an occupied target, a tampered stage the loader's checker must refuse"
	@echo "make selftest-gates     prove the gates reject deliberately bad input (an unlisted import, a UCRT import, an over-budget size, a missing budget, a global constructor, a __builtin_cpu_supports call, an unreadable archive, a disallowed include, a wrong export table) and a mismatched toolchain pin"
	@echo "make check-no-oracle    fail on a built DLL that holds the test-build-only oracle's marker or log strings (part of gates)"
	@echo "make check-no-automation  fail on a release DLL under build/ (or a staged tree) that holds the automation module's marker (part of gates)"
	@echo "make check-automation-separate  require that the automation module is outside the default module list (part of gates)"
	@echo "make check-automation-marker  once modules/automation/module.mk exists, require its sources to define and touch the marker (part of gates)"
	@echo "make check-automation-no-exit  fail if the automation module's sources hold any way to end the process (part of gates)"
	@echo "make build-automation   build the agent-automation module (CEF-005; never part of make build) into build/automation/ and pass its gates"
	@echo "make stage-automation [OUT=dir]  stage the module's only stage, a kind=developer stage (DLL, sidecar, default configuration: enabled=true and no other key; refreshed in place), and check it; installs nothing"
	@echo "make check-automation-package STAGE=dir  check a developer stage: kind=developer, one DLL with the marker, enabled=true with no other key and no options, sidecar agrees with the descriptor, manifest matches"
	@echo "make release [RELEASE_OUT=dir] [ALLOW_DIRTY=1]  build the two release archives (the fixes bundle, made from make stage-play, and civ4-engine-fixes-<ver>-dev-automation.zip) from one commit and the ENGINE_FIXES_VERSION file, with their SHA-256 files, and fail unless neither holds the other's stage, a kind=test stage or an oracle string; publishes nothing"
	@echo "make selftest-release   plant each fault the release's cross-checks must reject (a marker, an oracle string, a kind=test stage or a developer stage in the bundle, a for-play, a kind=test or a second stage in the developer archive or an oracle string in it, a second DLL, a stripped marker, a version that differs from ENGINE_FIXES_VERSION)"
	@echo "make selftest-automation-gate  prove check-no-automation rejects a planted marker and accepts a clean file; build, stage and check the module's developer stage and reject every planted fault"
	@echo "make selftest-oracle-gate  prove check-no-oracle rejects a deliberately oracle-bearing DLL and accepts a clean one"
	@echo "make check-sdk-headers  compile the vendored SDK headers as C11 and as C++20 with the module build flags"
	@echo "make check-signatures   check every .sighash (window rules per file, no overlap per image, and none against the loader's windows for the same image)"
	@echo "make selftest-signatures  prove check-signatures rejects a short window, an overlapping window and a window overlapping a loader window"
	@echo "make selftest-sigtable  generate the compile-in signature table from synthetic windows, check it natively (ASan, UBSan) against an independent oracle and an empty set, and prove a changed .sighash changes the DLL and an unparseable one fails the build"
	@echo "make check-nobytes      the repository-wide no-bytes gate (CML-002 items 6 and 9), the loader's vendored gate"
	@echo "make selftest-nobytes   prove check-nobytes rejects a planted file of every forbidden kind"
	@echo "make nobytes-rules-hash print the no-bytes rule-set id and tool-body id (civ4-mod-loader must print the same two)"
	@echo "make test-harness       the pytest tests of the agent test driver in harness/ (pytest is a development dependency; part of make test)"
	@echo "make check-manager-contract  the harness's copy of civ4ml-manager's contract fixtures equals the manager's own (CIV4ML_MANAGER_REPO, default ../civ4ml-manager)"
	@echo "make selftest-manager-contract  prove check-manager-contract rejects a changed, a missing and an extra fixture"
	@echo "make check-py24         the Python 2.4 syntax lint of the scripts the game runs (tools/py24-files.txt), with civ4-debug-tools' checker (the sibling checkout, or CIV4_PY24_CHECK)"
	@echo "make check-game-api     hold the game names the harness's scripts use to a Caveman2Cosmos checkout: C2C_REPO=dir [C2C_REV=rev] (not in make check)"
	@echo "make selftest-py24      prove check-py24 rejects a planted with statement and f-string and accepts a clean file"
	@echo "make test-loader-hosted [LOADER_SRC=dir]  run each module through the loader's real module host (compiled in place from the civ4-mod-loader checkout; default ../civ4-mod-loader; ASan and UBSan)"
	@echo "make bench-probe-scan LOADER_SRC=dir TEST_BUILD=1 [PERCENT=n] [MODE=full|default]  time the Steam probe's hash scan natively over a synthetic buffer (not part of make check, not a test)"
	@echo "(the register-call shim's Wine test, test-regcall-wine, runs only in civ4-mod-loader: make test-wine there; CML-005 item 7)"
	@echo "make check              verify-vendor, selftest-vendor, build, selftest-fresh-build, gates, selftest-gates, check-sdk-headers, test, selftest-stage, check-sidecars, check-pdb-requests, selftest-sidecars, test-sidecar-corpus, selftest-stage-play, selftest-stage-test, check-signatures, selftest-signatures, selftest-sigtable, check-nobytes, selftest-nobytes, check-py24, selftest-py24, test-loader-hosted, check-manager-contract, selftest-manager-contract (the full gate)"
	@echo "make clean              remove build/ (the fetched toolchain stays)"

toolchain: $(TC_STAMP)

# The vendored script is verified first: this target runs it.
toolchain-verify: verify-vendor
	bash $(TOOLCHAIN_SH) $(TOOLCHAIN_ARGS) verify

# Everything built from the vendored files is built only after they verify. The toolchain stamp (every
# object and every DLL depends on it) takes the check as an order-only prerequisite: it runs first and
# never makes the stamp look out of date.
$(TC_STAMP): | verify-vendor

build: verify-vendor $(DLLS)

check: verify-vendor selftest-vendor build selftest-fresh-build gates selftest-gates selftest-oracle-gate selftest-automation-gate check-sdk-headers test selftest-stage \
       check-sidecars check-pdb-requests selftest-sidecars selftest-sidecars-repo check-option-reads selftest-option-reads selftest-option-reads-repo test-sidecar-corpus check-memory selftest-memory selftest-stage-play selftest-stage-test check-signatures selftest-signatures selftest-sigtable check-nobytes selftest-nobytes check-py24 selftest-py24 test-loader-hosted \
       check-manager-contract selftest-manager-contract

clean:
	rm -rf $(BUILD)

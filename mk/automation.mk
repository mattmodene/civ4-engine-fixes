# mk/automation.mk
#
# Purpose: keeps the agent-automation module (modules/automation/; off by default, released only as a separate developer
#          package, CEF-005) out of every default artefact. `check-no-automation` (part of `make gates`) fails on any DLL
#          under build/ outside the module's own build root (build/automation/), or in a `make stage-play` or `make stage-test` tree, that holds the
#          module's marker (tools/check-no-automation.py, marker in modules/automation/marker.h); `check-automation-separate`
#          (part of `make gates`) requires that no DLL of the default build is automation's and that mk/modules.mk keeps
#          the module out of the default module list; `check-automation-no-exit` (part of `make gates`) holds that the
#          module's sources have no way to end the process; `selftest-automation-gate` (part of `make check`) proves the gate
#          rejects a planted marker (ASCII and UTF-16, in a file and inside a staged-tree directory) and accepts a clean
#          file, and runs the developer-stage plants (mk/automation-package.mk builds, stages and checks the module's own
#          stage). The module's build is mk/automation-build.mk, a make of its own.
# Authors: Matt Modene (@mattmodene)

CHECK_NO_AUTOMATION := tools/check-no-automation.py
AUTOMATION_HEADER   := modules/automation/marker.h
# The staging manifests read by `make stage-play` and `make stage-test` (CEF-004 item 3, CEF-006 item 3).
STAGE_MANIFESTS     := tools/stage-manifest.txt tools/stage-manifest-test.txt

.PHONY: check-no-automation check-automation-separate check-automation-marker selftest-automation-gate

# The scope (CEF-005 item 5, review M2): every DLL under build/ except the module's own root build/automation/, the gates' own
# fixtures in build/selftest/ and the throwaway Wine prefix of test-regcall-wine in build/wine/ (not a release artefact;
# tools/check-no-automation-scan.sh); the two default stage trees, `make stage-play` (stage/play) and `make stage-test` (stage/test);
# and the default bundle archive(s) of the release target (RELEASE_OUT, never the developer archive), read member by member. A path
# that does not exist is not scanned; with nothing to scan, the gate is exercised by selftest-automation-gate.
RELEASE_OUT ?= dist/release
NO_AUTOMATION_TREES = $(wildcard stage/play stage/test) $(filter-out %-dev-automation.zip,$(wildcard $(RELEASE_OUT)/civ4-engine-fixes-*.zip))

check-no-automation: verify-vendor
	$(need_dlls)
	@python3 -I -B $(CHECK_NO_AUTOMATION) --check-header $(AUTOMATION_HEADER)
	@bash tools/check-no-automation-scan.sh $(CHECK_NO_AUTOMATION) $(BUILD) $(NO_AUTOMATION_TREES)

# The module is built only by its own target, never by `make build`. The check reads the result: make's own list of
# makefiles it included, the default build's object and archive list, and its DLL names (tools/check-automation-separate.sh).
# A commented-out filter in mk/modules.mk therefore does not pass once a modules/automation/module.mk exists.
AUTOMATION_SEP := tools/check-automation-separate.sh

check-automation-separate: verify-vendor
	@bash $(AUTOMATION_SEP) layout "$(MAKEFILE_LIST)" "$(DLL_LINK_INPUTS)" "$(notdir $(DLLS))"
	@for m in $(STAGE_MANIFESTS); do bash $(AUTOMATION_SEP) manifest $$m || exit 1; done

# Once modules/automation/module.mk exists, its sources must define and touch the marker (modules/automation/marker.h).
check-automation-marker:
	@bash $(AUTOMATION_SEP) marker modules/automation

selftest-automation-gate: check-automation-separate check-automation-marker selftest-automation-package selftest-release
	@set -e; d=$(SELFTEST_DIR)/automation-gate.$$$$; mkdir -p $$d/tree/sub; \
	python3 -I -B $(CHECK_NO_AUTOMATION) --check-header $(AUTOMATION_HEADER); \
	m=$$(sed -n 's/.*CIV4CEF_AUTOMATION_MARKER *"\(.*\)"/\1/p' $(AUTOMATION_HEADER)); \
	[ -n "$$m" ] || { echo "selftest-automation-gate: FAILED: no marker in the header"; exit 1; }; \
	printf 'MZ\0\0clean module\0' > $$d/clean.dll; \
	printf 'MZ\0\0%s\0\0' "$$m" > $$d/ascii.dll; \
	{ printf 'MZ\0\0'; printf '%s' "$$m" | iconv -f ascii -t utf-16le; } > $$d/utf16.dll; \
	printf 'plain' > $$d/tree/a.txt; cp $$d/ascii.dll $$d/tree/sub/m.dll; \
	python3 -I -B $(CHECK_NO_AUTOMATION) $$d/clean.dll > /dev/null; \
	for f in $$d/ascii.dll $$d/utf16.dll $$d/tree; do \
	    if python3 -I -B $(CHECK_NO_AUTOMATION) $$f > /dev/null; then echo "selftest-automation-gate: FAILED: the gate accepted $$f"; exit 1; fi; done; \
	rc=0; python3 -I -B $(CHECK_NO_AUTOMATION) $$d/absent.dll > /dev/null 2>&1 || rc=$$?; \
	[ "$$rc" -eq 2 ] || { echo "selftest-automation-gate: FAILED: an unreadable path did not give exit 2 (got $$rc)"; exit 1; }; \
	bash tools/selftest-automation-separate.sh $$d/sep; \
	bash tools/selftest-automation-scan.sh $$d/scan; \
	echo "selftest-automation-gate: the gate accepted a clean file, rejected the marker as ASCII, as UTF-16 and inside a staged tree, and refused an unreadable path"; \
	rm -rf "$$d"

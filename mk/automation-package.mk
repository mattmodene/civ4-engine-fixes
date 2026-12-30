# mk/automation-package.mk
#
# Purpose: the build, the native tests, the stage and the package gate of the agent-automation module (CEF-005), kept apart
#          from the default build. Included after mk/stage.mk (it names the loader's parser command) and after the vendored
#          native test macros. Nothing here adds a DLL to the default build, and nothing stages the module into
#          `make stage-play` or `make stage-test`; `make check-automation-separate` and `make check-no-automation` (mk/automation.mk) hold that.
#            build-automation        build build/automation/automation.dll as a make of its own (mk/automation-build.mk) and
#                                    pass the import, size, export, constructor, marker and oracle gates on it
#            stage-automation        write the module's only stage, a kind=developer stage (tools/stage-automation.sh), and
#                                    check it (check-automation-package); OUT=dir ALLOW_OUTSIDE=1 as `make stage-play`; an existing stage is refreshed in place
#            check-automation-package  check a developer stage against the module's descriptor (STAGE=dir; default stage/automation)
#            check-automation-no-exit  the module's sources have no way to end the process (CEF-005 item 14)
#            check-automation        build-automation, the source scan, the package check over a scratch stage, the gates'
#                                    selftests (selftest-automation-gate) and the native tests; part of `make check`
# Authors: Matt Modene (@mattmodene)

.PHONY: fresh-automation-dll build-automation stage-automation check-automation-package check-automation-no-exit check-automation selftest-automation-package

# A separate make (mk/automation-build.mk) so the repository's own Makefile never includes modules/automation/module.mk.
build-automation: verify-vendor check-automation-separate
	$(MAKE) --no-print-directory -f mk/automation-build.mk automation-gates

# The module's DLL against a second build from nothing, as fresh-dll does for the default modules (mk/stage.mk).
fresh-automation-dll: build-automation
	bash tools/fresh-build.sh $(BUILD) automation "$(LOADER_SRC)" $(BUILD)/automation/automation.dll

# The module's constants as the sidecar must state them, read from its own sources by a host command.
AUTOMATION_DESCRIBE := $(BUILD)/tools/automation-describe
AUTOMATION_DESCRIBE_TXT := $(BUILD)/tools/automation-describe.txt
AUTOMATION_CORE_CPP := modules/automation/core/pump.cpp modules/automation/core/iface.cpp modules/automation/core/command.cpp \
                       modules/automation/core/direct_fill.cpp modules/automation/core/map_report.cpp
# The module's own signature table (mk/automation-sigtable.mk, included by mk/sigtable.mk) and the lookup: what module.cpp links.
AUTOMATION_TABLE_CPP := vendor/loader/lib/sigtable/sigtable.cpp $(SIGTABLE_SRC_automation)
$(AUTOMATION_DESCRIBE): tools/automation-describe.cpp modules/automation/module.cpp $(AUTOMATION_CORE_CPP) $(AUTOMATION_TABLE_CPP) \
                        $(wildcard modules/automation/core/*.h) modules/automation/marker.h vendor/loader/lib/fixkit/disable.cpp vendor/loader/lib/fixkit/pe_text.h
	@mkdir -p $(BUILD)/tools
	$(NATIVE_CXX) -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -O1 -I. -Ivendor/loader -o $@ tools/automation-describe.cpp \
	    modules/automation/module.cpp $(AUTOMATION_CORE_CPP) $(AUTOMATION_TABLE_CPP) vendor/loader/lib/fixkit/disable.cpp
$(AUTOMATION_DESCRIBE_TXT): $(AUTOMATION_DESCRIBE)
	$(AUTOMATION_DESCRIBE) > $@

STAGE ?= stage/automation
check-automation-package: verify-vendor $(AUTOMATION_DESCRIBE_TXT)
	python3 -I -B tools/check-automation-package.py "$(STAGE)" $(AUTOMATION_DESCRIBE_TXT) ENGINE_FIXES_VERSION

# `make stage-automation` refreshes its stage in place (an existing developer stage of this producer is replaced atomically; any other occupant of
# OUT is refused); the package check runs last, over what was written.
stage-automation: refuse-build-override refuse-test-build fresh-automation-dll check-automation-no-exit $(INI_CHECK) $(STAGE_CHECK) $(AUTOMATION_DESCRIBE_TXT)
	bash tools/stage-automation.sh --ini-check $(INI_CHECK) --stage-check $(STAGE_CHECK) $(if $(OUT),--out "$(OUT)") $(if $(ALLOW_OUTSIDE),--allow-outside)
	python3 -I -B tools/check-automation-package.py $(or $(OUT),stage/automation) $(AUTOMATION_DESCRIBE_TXT) ENGINE_FIXES_VERSION

check-automation-no-exit:
	@python3 -I -B tools/check-automation-no-exit.py modules/automation

# The whole chain on a scratch stage (inside the module's own build root, which the default release scan never reads): the real DLL,
# the real stage script, the real package check. The scratch is named after the running make, so two `make check` in one checkout do not empty
# each other's; it is removed when the target passes and left to be read when it fails. Plants live in tests/tools/test_automation_gates.py (selftest-automation-gate).
AUTOMATION_SCRATCH := $(BUILD)/automation/selftest.$(shell echo $$PPID)
selftest-automation-package: build-automation $(INI_CHECK) $(STAGE_CHECK) $(AUTOMATION_DESCRIBE_TXT) $(SELFTEST_DIR)/good.dll
	@rm -rf $(AUTOMATION_SCRATCH)/package
	bash tools/stage-automation.sh --ini-check $(INI_CHECK) --stage-check $(STAGE_CHECK) --out $(AUTOMATION_SCRATCH)/package/stage > /dev/null
	python3 -I -B tools/check-automation-package.py $(AUTOMATION_SCRATCH)/package/stage $(AUTOMATION_DESCRIBE_TXT) ENGINE_FIXES_VERSION
	bash tools/selftest-stage-automation.sh $(INI_CHECK) $(STAGE_CHECK)
	bash tools/selftest-stage-automation-refresh.sh $(INI_CHECK) $(STAGE_CHECK)
	@if python3 -I -B vendor/loader/tools/check-imports.py --allow tools/import-allowlist-automation.txt $(SELFTEST_DIR)/good.dll > /dev/null 2>&1; then \
	    echo "selftest-automation-package: FAILED: the empty import allow-list accepted a DLL that has an import"; exit 1; fi
	@echo "selftest-automation-package: the empty import allow-list rejected a DLL that has an import (build/selftest/good.dll)"
	python3 -I -B tests/tools/test_automation_gates.py $(AUTOMATION_SCRATCH)/package/plants $(AUTOMATION_SCRATCH)/package/stage $(AUTOMATION_DESCRIBE_TXT) ENGINE_FIXES_VERSION
	@rm -rf $(AUTOMATION_SCRATCH)/package; rmdir --ignore-fail-on-non-empty $(AUTOMATION_SCRATCH)

check-automation: check-automation-no-exit selftest-automation-package

# Native tests (host compiler, ASan and UBSan). The pump against a fake port; the interface checks against a fake interface
# whose vtable is inside or outside a stated `.text`; the command channel against both; the module's entry points against a
# fake loader.
$(eval $(call add_native_test,test-automation-pump,tests/automation/test_pump.cpp modules/automation/core/pump.cpp))
$(eval $(call add_native_test,test-automation-iface,tests/automation/test_iface.cpp modules/automation/core/iface.cpp))
$(eval $(call add_native_test,test-automation-command,tests/automation/test_command.cpp $(AUTOMATION_CORE_CPP)))
$(eval $(call add_native_test,test-automation-map-report,tests/automation/test_map_report.cpp modules/automation/core/map_report.cpp))
$(eval $(call add_native_test,test-automation-direct-fill,tests/automation/test_direct_fill.cpp modules/automation/core/direct_fill.cpp modules/automation/core/iface.cpp $(AUTOMATION_TABLE_CPP)))
$(eval $(call add_native_test,test-automation-module,tests/automation/test_module.cpp modules/automation/module.cpp $(AUTOMATION_CORE_CPP) $(AUTOMATION_TABLE_CPP) vendor/loader/lib/fixkit/disable.cpp))

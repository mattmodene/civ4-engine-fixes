# mk/automation-build.mk
#
# Purpose: the build of the agent-automation module (CEF-005 item 2), a make of its own. `make build-automation` runs
#          `make -f mk/automation-build.mk automation-gates`. It is separate on purpose: the repository's Makefile never
#          includes modules/automation/module.mk, so `make check-automation-separate` can read the default build's real
#          include list and fail if the module ever joins it. This makefile builds the DLL into build/automation/ (a root the
#          default release scan, `check-no-automation`, never reads) with the loader's vendored build macros and toolchain,
#          then runs the same gates the default modules pass, with the import allow-list EMPTY (tools/import-allowlist-automation.txt): size budget (its own file, because
#          tools/size-budget.txt is checked against the default build's DLL list), export table, no start-up tables, and the
#          marker (`check-no-automation.py --require`). The no-STL gate reads the sources (check-no-stl scans modules/).
#          Run from the repository root, after `make verify-vendor` (the parent target does).
# Authors: Matt Modene (@mattmodene)

shq = '$(subst ','\'',$(1))'
LOADER_PREFIX  := vendor/loader/
TOOLCHAIN_ARGS := --lock $(call shq,$(CURDIR)/vendor/loader/toolchain.lock) --dir $(call shq,$(CURDIR)/.toolchain)

include vendor/loader/mk/common.mk

# The same shared library as the default build (the kit's fragment), built with the same flags into the same archive path.
include vendor/loader/mk/fixkit.mk
# The signature lookup (the kit's fragment: the same library and archive path as the default build's) and the module's own table, the
# `automation-*` windows of the exe images (mk/automation-sigtable.mk), generated into this make's build root.
include vendor/loader/mk/sigtable.mk
include mk/automation-sigtable.mk
$(eval $(call add_target_lib,sigtable-automation,$(SIGTABLE_SRC_automation)))

include modules/automation/module.mk

AUTOMATION_DLL := $(AUTOMATION_OUT)/automation.dll
AUTOMATION_BUDGET := tools/size-budget-automation.txt
# The module's own import allow-list: empty (tools/import-allowlist-automation.txt), not the loader's, so GetProcAddress and
# LoadLibraryW cannot be used to reach an exit call by a name the source never spells.
AUTOMATION_ALLOW := tools/import-allowlist-automation.txt
GATE_TOOLS := vendor/loader/tools

.PHONY: automation-dll automation-gates
automation-dll: $(AUTOMATION_DLL)

automation-gates: automation-dll
	python3 -I -B $(GATE_TOOLS)/check-imports.py --allow $(AUTOMATION_ALLOW) $(AUTOMATION_DLL)
	bash $(GATE_TOOLS)/check-size.sh $(AUTOMATION_BUDGET) $(AUTOMATION_DLL)
	python3 -I -B vendor/loader/tests/sdk/check_exports.py $(AUTOMATION_DLL)
	python3 -I -B $(GATE_TOOLS)/check-no-ctors.py --tc-bin $(TC_BIN) $(automation_OBJS) $(automation_ARCHIVES)
	python3 -I -B tools/check-no-automation.py --require $(AUTOMATION_DLL)
	# The developer archive ships this DLL: no test-build oracle string may be in it (CEF-006 item 5). `make gates` reads only the
	# default build's DLLs, so the module's own gates check it here, before `make release` reads the archive.
	python3 -I -B tools/check-no-oracle.py $(AUTOMATION_DLL)
	@echo "build-automation: $(AUTOMATION_DLL) built and passed the import, size, export, constructor, marker and oracle gates"

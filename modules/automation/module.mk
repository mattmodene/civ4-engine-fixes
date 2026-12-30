# modules/automation/module.mk
#
# Purpose: adds the agent-automation module (CEF-005) to ITS OWN build: its DLL, build/automation/automation.dll. This file is
#          included only by mk/automation-build.mk, the makefile that `make build-automation` runs as a separate make.
#          mk/modules.mk filters modules/automation/ out of the default module list and the Makefile never includes this
#          file, so `make build` never builds the module and `make check-automation-separate` (which reads make's real
#          include list and the default build's link list) holds that line. The DLL is made with the vendored dll_rules
#          macro, not add_dll: it never joins DLLS, so no default gate or default stage can see it.
#          It links the shared library `fixkit` (the self-disable and the DLL entry point; the header-only `.text` finder), the
#          signature lookup `sigtable` and its own table `sigtable-automation` (the `automation-*` windows of the exe images
#          only, mk/automation-sigtable.mk; the two direct terrain-fill routines), and nothing else: no hook of its own (its
#          one interposition is the loader's), and no import library but kernel32, which is on the loader's allow-list (the
#          module's own import allow-list is empty).
# Authors: Matt Modene (@mattmodene)

AUTOMATION_SOURCES := modules/automation/module.cpp modules/automation/core/pump.cpp modules/automation/core/iface.cpp \
                      modules/automation/core/command.cpp modules/automation/core/direct_fill.cpp modules/automation/core/map_report.cpp
AUTOMATION_OUT := $(BUILD)/automation

$(eval $(call dll_rules,automation,$(AUTOMATION_OUT),$(AUTOMATION_SOURCES),-lkernel32,,fixkit sigtable sigtable-automation))

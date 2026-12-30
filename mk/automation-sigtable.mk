# mk/automation-sigtable.mk
#
# Purpose: the agent-automation module's own compile-in signature table (CEF-005 item 10; vendor/loader/lib/sigtable/sigtable.h): the
#          windows of the exe images whose file stem is `automation-*` (the two direct terrain-fill routines, fill-light and
#          fill-rebuild), and no other window. The vendored tools/gen-sigtable.py (CML-005) writes it into $(BUILD)/gen/sigtable_automation.cpp (never
#          committed). Included by mk/sigtable.mk (the repository's make: the module's native tests, the
#          loader-hosted test and the descriptor reader, mk/automation-package.mk, compile it in) and by mk/automation-build.mk (the module's own make,
#          which links it into automation.dll); the minimap's exe table leaves these windows out (mk/sigtable.mk,
#          the exe set's excluded stems). It defines no DLL and no archive, so including it changes nothing of the default build.
#          Nothing is read at run time.
# Authors: Matt Modene (@mattmodene)

SIGTABLE_SRC_automation := $(BUILD)/gen/sigtable_automation.cpp
SIGTABLE_INPUTS_automation := $(sort $(wildcard signatures/exe-*/automation-*.sighash))
$(eval $(call flags_stamp,$(BUILD)/gen/.sigfiles-automation,exe-* / automation-* / $(SIGTABLE_INPUTS_automation)))

$(SIGTABLE_SRC_automation): $(LOADER_PREFIX)tools/gen-sigtable.py $(LOADER_PREFIX)tools/hash-signature.py $(SIGTABLE_INPUTS_automation) $(BUILD)/gen/.sigfiles-automation
	@mkdir -p $(dir $@)
	python3 -I -B $(LOADER_PREFIX)tools/gen-sigtable.py --signatures signatures --out $@ --images 'exe-*' --names 'automation-*'
